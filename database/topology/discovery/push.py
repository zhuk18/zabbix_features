#!/usr/bin/env python3
"""
push.py — topology discovery "push" component (topology-3-push-delivery.md, Trapper delivery mechanism).

Runs near a reporter/segment: walks a device with net-snmp's snmpbulkwalk, decodes the walk the way the two preprocessing steps of "Topology by SNMP"
do ("SNMP walk to JSON" and topology_rows.js; extract and decode only, LLD spec §4), and sends the contract rows per rule (ports, LLDP) to Zabbix trapper DISCOVERY rules with a
topology_type (template "Topology by push": topology.push.ports, topology.push.lldp), each with the time the walk finished (zabbix_sender -T),
plus the heartbeat (topology.push.heartbeat). The server stores them as topo_lld_snapshot rows, the same table the SNMP-walk LLD template fills,
so the run reconciles both transports on one path. A rule whose collection failed is left out of the call (failed != empty, FR 5.d): the last
snapshot then stays. This file is the second implementation of those steps: it gives the same rows for the same walk; step_golden/ is the
test (test_push.py).

No access to topo_nodes/topo_edges or DB here — only SNMP reach to the segment and network reach to zabbix_sender's trapper port. This component
has zero Zabbix API dependency: no auth token, no API client. The trapper items must exist on the reporter's Host (template "Topology by push").
It does NOT reimplement the trapper wire protocol (shells out to the zabbix_sender binary) nor SNMP (net-snmp CLI).

Credentials/config: never hardcoded. SNMP community strings live in the --config reporters file, which is expected to be gitignored if it holds
anything sensitive (see database/topology/discovery/reporters.example.json for the shape).

Usage:
  push.py --config reporters.json [--reporter Switch1] [--dry-run]
  push.py --name Switch1 --zabbix-host Switch1 --mgmt-ip 192.0.2.11 \\
          --snmp-target 127.0.0.1 --snmp-port 1611 --snmp-community zbxlab [--dry-run]

If zabbix_sender reports that a target item doesn't exist, the reporter's Host is missing the template "Topology by push": attach it and re-run
(a deployment mistake to fix, not something this script retries around).

Env vars:
  ZABBIX_SENDER_SERVER  Zabbix server/proxy trapper host (default: 127.0.0.1)
  ZABBIX_SENDER_PORT    Zabbix server/proxy trapper port (default: 10051)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
ZABBIX_SENDER_BIN = os.path.join(REPO_ROOT, "bin", "zabbix_sender")



LLDP_PORT_ID_SUBTYPES = {
    1: "interfaceAlias",
    2: "portComponent",
    3: "macAddress",
    4: "networkAddress",
    5: "interfaceName",
    6: "agentCircuitId",
    7: "local",
}
LLDP_CHASSIS_ID_SUBTYPES = {
    1: "chassisComponent",
    2: "interfaceAlias",
    3: "portComponent",
    4: "macAddress",
    5: "networkAddress",
    6: "interfaceName",
    7: "local",
}





class SnmpError(Exception):
    pass










@dataclass
class ReporterConfig:
    name: str
    zabbix_host: str
    mgmt_ip: str
    snmp_target: str
    snmp_port: int = 161
    snmp_community: str = "public"
    snmp_version: str = "2c"








def load_reporters(config_path: str) -> list[ReporterConfig]:
    with open(config_path) as fh:
        data = json.load(fh)
    return [ReporterConfig(
        name=r["name"],
        zabbix_host=r["zabbix_host"],
        mgmt_ip=r["mgmt_ip"],
        snmp_target=r["snmp_target"],
        snmp_port=int(r.get("snmp_port", 161)),
        snmp_community=r.get("snmp_community", "public"),
        snmp_version=r.get("snmp_version", "2c"),
    ) for r in data]














# ---- contract rows (topology-3-push-delivery.md "`push.py`") ----
#
# A second implementation of topology_rows.js, for the sources ports and lldp. It works on the same
# text the walk[] item returns, one variable per line: ".1.3.6... = TYPE: value". Identity strings (chassis ids, MACs,
# management IPs) must come out byte for byte as the script emits them; step_golden/expected/ is the test.

RULE_PORTS_KEY = "topology.push.ports"
RULE_LLDP_KEY = "topology.push.lldp"
# Heartbeat of the template "Topology by push" (topology-3-push-delivery.md "Template Topology by push").
HEARTBEAT_KEY = "topology.push.heartbeat"

# The OIDs ports + LLDP need (a subset of step_golden/walk_oids.txt). CDP, FDB and LAG are not collected by push.py.
CONTRACT_WALK_OIDS = [
    "1.3.6.1.2.1.1.5",                 # sysName
    "1.3.6.1.2.1.2.2.1",               # ifTable
    "1.3.6.1.2.1.31.1.1.1.1",          # ifName
    "1.3.6.1.2.1.31.1.1.1.15",         # ifHighSpeed
    "1.0.8802.1.1.2.1.3.2",            # lldpLocChassisId
    "1.0.8802.1.1.2.1.3.7",            # lldpLocPortTable
    "1.0.8802.1.1.2.1.4.1",            # lldpRemTable
    "1.0.8802.1.1.2.1.4.2",            # lldpRemManAddrTable
]
LLDP_LOC_CHASSIS_ID_FULL = "1.0.8802.1.1.2.1.3.2.0"
IF_TYPE_BASE = "1.3.6.1.2.1.2.2.1.3"


class WalkUnusable(Exception):
    """The walk holds no variables, or no ifType, or it is garbage text (a non-numeric OID part): the rules cannot be told from an empty device."""


def _walk_error(message: str) -> WalkUnusable:
    return WalkUnusable("cannot parse the SNMP walk: " + message)


def _trim_walk(text: str) -> str:
    """Leading blank lines and lines that start with '#' are comments (the synthetic fixtures begin with one; no walk of a device does); trailing white
    space is dropped. Only the edges are touched."""
    pos = 0
    while True:
        end = pos
        while end < len(text) and text[end] in " \t\r":
            end += 1
        if end >= len(text) or text[end] not in "#\n":
            break
        nl = text.find("\n", end)
        if nl < 0:
            return ""
        pos = nl + 1
    return text[pos:].rstrip(" \t\r\n")


_OID_CHARS = re.compile(r"[.0-9]*")
_TYPE_CHARS = re.compile(r"[A-Za-z0-9-]*")


def _is_upper(ch: str) -> bool:
    return "A" <= ch <= "Z"


def parse_walk(text: str) -> dict[str, tuple[str, str]]:
    """{oid (no leading dot): (type, raw)} of the `walk[]` text (topology-2-lld-delivery.md §4.1): a port of Zabbix's walk parser
    (`preproc_snmp_walk_to_pairs` of src/libs/zbxpreproc, the one "SNMP walk to JSON" uses), so that push.py accepts exactly what that step accepts and fails on the rest (LLD spec 2.12
    §6.2: garbage text is an error, never a dropped line): WalkUnusable "cannot parse the SNMP walk: <the message of the parser>". A line is
    `<OID> = [<TYPE>: ]<value>`; a quoted value may hold raw line feeds; a Hex-STRING or BITS value goes on in the lines that do not start with '.'; a line
    `No more variables left in this MIB View` or `NULL` is accepted and has no value (not stored). The first value of an OID wins, as in the step."""
    text = _trim_walk(str(text))
    rows: dict[str, tuple[str, str]] = {}
    pos, n = 0, len(text)
    type_buf = ""                       # Zabbix's parser keeps the type of the previous line for a line that has none
    while pos < n:
        m = _OID_CHARS.match(text, pos)
        if m.end() == pos:
            raise _walk_error("invalid OID format")
        oid = m.group(0)
        p = m.end()
        while p < n and text[p] == " ":
            p += 1
        if p >= n or text[p] != "=":
            raise _walk_error("invalid value separator following OID")
        p += 1
        has_value = True
        explicit_type = ""
        while True:                     # reparse_type
            while p < n and text[p] == " ":
                p += 1
            if p < n and _is_upper(text[p]):
                tm = _TYPE_CHARS.match(text, p + 1)
                word, p = text[p:tm.end()], tm.end()
                type_buf = explicit_type = word
                if p >= n or text[p] != ":":
                    if word == "No" and text.startswith(" more variables", p):
                        has_value = False
                        while p < n and text[p] != "\n":
                            p += 1
                        break
                    if word == "NULL" and (p >= n or text[p] == "\n"):
                        has_value = False
                        break
                    if word == "Wrong" and text.startswith(" Type", p):
                        while p < n and text[p] not in ":\n":
                            p += 1
                        if p < n and text[p] == ":":
                            p += 1
                            continue
                    raise _walk_error("invalid value type format")
                p += 1
                while p < n and text[p] == " ":
                    p += 1
                if word == "Opaque":
                    continue
            break
        if has_value:
            value_type = type_buf
            start = p
            if p < n and text[p] == '"':
                q, escape = p + 1, False
                while q < n and (text[q] != '"' or escape):
                    escape = (not escape) and text[q] == "\\"
                    q += 1
                if q >= n:
                    raise _walk_error("invalid text following value")        # an unterminated quote: Zabbix's parser stops at the quote
                q += 1
            else:
                nl = text.find("\n", p)
                if nl < 0:
                    q = n
                else:
                    q = nl
                    if value_type in ("Hex-STRING", "BITS"):
                        while q + 1 < n and text[q + 1] != ".":
                            q += 1
                    elif value_type == "STRING":
                        while q + 1 < n and not (text[q] == "\n" and text[q + 1] == "." and q + 2 < n and text[q + 2].isdigit()):
                            q += 1
            raw = text[start:q]
            p = q
            oid_key = oid.lstrip(".")
            if oid_key not in rows:
                rows[oid_key] = (explicit_type or "STRING", raw)          # a line without a type is a STRING here, as before; the previous type only decides how far the value goes
        if p < n and text[p] != "\n":
            raise _walk_error("invalid text following value")
        pos = p + 1
    return rows


# --- decoding (topology-6-normalization.md §3): the only thing the script and push.py do to a value; the same rules as topology_rows.js ---
def _hex_bytes(raw: str) -> bytes:
    return bytes(int(o, 16) for o in re.split(r"[\s:]+", raw.strip()) if o)


def _hex_form(raw: bytes) -> str:
    """The hex form: lower case pairs separated by ':'."""
    return ":".join("%02x" % b for b in raw)


def _has_control(text: str) -> bool:
    return any(c == "\x7f" or (c < " " and c != "\t") or "\x80" <= c <= "\x9f" for c in text)


def text_or_hex(raw: bytes) -> str:
    """A text column from a Hex-STRING: trailing NUL bytes removed; the rest is text when it is valid UTF-8 without a control character other than tab,
    else the hex form of ALL the bytes, the trailing NUL bytes included (normalization 0.9 section 3: a last `00` of a binary value is a byte)."""
    trimmed = raw.rstrip(b"\0")
    try:
        text = trimmed.decode("utf-8")
    except UnicodeDecodeError:
        return _hex_form(raw)
    return _hex_form(raw) if _has_control(text) else text


def _desc(row: tuple[str, str]) -> str:
    """{#REM_SYS_DESC} (LLD spec §4.4), as topo_decode_desc: line feeds and carriage returns do not make a Hex-STRING the hex form; each run with a control
    character becomes one space; trimmed."""
    if row[0] == "Hex-STRING":
        raw = _hex_bytes(row[1])
        try:
            text = raw.rstrip(b"\0").decode("utf-8")
        except UnicodeDecodeError:
            text = _hex_form(raw)
        if _has_control(text.replace("\n", " ").replace("\r", " ")):
            text = _hex_form(raw)
    else:
        text = _unquote(row[1])
    return re.sub("[ ]*[\x00-\x1f\x7f-\x9f][\x00-\x20\x7f-\x9f]*", " ", text).strip(" ")


def _unquote(raw: str) -> str:
    """A STRING value as the walk[] text has it: surrounding quotes removed, `\\X` unescaped once (a raw line feed stays); no trim inside."""
    raw = raw.strip()
    if len(raw) > 1 and raw[0] == '"' and raw[-1] == '"':
        return re.sub(r"\\(.)", r"\1", raw[1:-1], flags=re.S)
    return raw


def _text(row: tuple[str, str]) -> str:
    """A text column: a STRING as it is, a Hex-STRING as text or the hex form."""
    return text_or_hex(_hex_bytes(row[1])) if row[0] == "Hex-STRING" else _unquote(row[1])


def _binary(row: tuple[str, str]) -> str:
    """A binary column (macAddress and networkAddress ids, ifPhysAddress): the hex form; a STRING is passed as text."""
    return _hex_form(_hex_bytes(row[1])) if row[0] == "Hex-STRING" else _unquote(row[1])


def _decode(row: tuple[str, str]) -> str:
    """A number or enum column: Hex-STRING as colon hex, quotes stripped, "name(3)" -> "3"."""
    row_type, raw = row[0], row[1].strip()
    if row_type == "Hex-STRING":
        return ":".join(o.lower() for o in raw.split())
    if len(raw) > 1 and raw[0] == '"' and raw[-1] == '"':
        return raw[1:-1].strip()
    if row_type in ("INTEGER", "Gauge32", "Counter32", "Unsigned32"):
        m = re.search(r"\((-?[0-9]+)\)\s*$", raw)
        if m:
            raw = m.group(1)
    return raw


def _id(row: tuple[str, str], subtype, chassis: bool) -> str:
    """A chassis (chassis=True) or port id by its subtype: macAddress and networkAddress are binary, the other subtypes are text; without a subtype the
    type of the value decides."""
    if not subtype:
        binary = row[0] == "Hex-STRING"
    elif chassis:
        binary = subtype in (4, 5)
    else:
        binary = subtype in (3, 4)
    return _binary(row) if binary else _text(row)


def _table(rows: dict, base: str) -> dict[str, tuple[str, str]]:
    prefix = base + "."
    return {oid[len(prefix):]: row for oid, row in rows.items() if oid.startswith(prefix)}


def _numeric_keys(obj: dict) -> list[int]:
    return sorted(int(k) for k in obj if re.match(r"^[0-9]+$", k))


def _parse_int(text: str):
    m = re.match(r"^\s*([+-]?[0-9]+)", text)
    return int(m.group(1)) if m else None


def _local_chassis(rows: dict) -> tuple[str, str]:
    """lldpLocChassisId only, with its subtype name; never guessed from a port MAC (model §6.4 step 7)."""
    row = rows.get(LLDP_LOC_CHASSIS_ID_FULL)
    if row is None:
        return "", ""
    subtype_row = rows.get("1.0.8802.1.1.2.1.3.1.0")
    subtype = (_parse_int(_decode(subtype_row)) if subtype_row is not None else None) or 0
    value = _id(row, subtype, True)
    return value, (LLDP_CHASSIS_ID_SUBTYPES.get(subtype, "") if value != "" else "")


def _speed(high_row, low_row) -> str:
    """Mbit/s: ifHighSpeed; when it is not there or is 0, ifSpeed (bit/s) unless that is 0 or its maximum (LLD spec §4.4)."""
    high = _decode(high_row) if high_row else ""
    low = _decode(low_row) if low_row else ""
    if (high == "" or (high.isdigit() and int(high) == 0)) and low.isdigit() and int(low) not in (0, 4294967295):
        return "{:.6f}".format(int(low) / 1000000).rstrip("0").rstrip(".")
    return high


def _put(row: dict, key: str, value) -> None:
    """An absent value is omitted, not written as an empty string (model §5.3)."""
    if value is not None and value != "":
        row[key] = value


def _with_chassis(row: dict, chassis: tuple[str, str]) -> dict:
    if chassis[0] != "":
        row["{#LOC_CHASSIS}"] = chassis[0]
        _put(row, "{#LOC_CHASSIS_TYPE}", chassis[1])
    return row


def rows_ports(rows: dict) -> list[dict]:
    """PORTS: one row per interface. Fails (WalkUnusable) when there is no ifType, like the script. The names are the walk's (ifName and
    ifDescr apart; ingest chooses)."""
    if not _table(rows, IF_TYPE_BASE):
        raise WalkUnusable("the walk holds no ifType (no IF-MIB)")
    base = "1.3.6.1.2.1.2.2.1"
    descr, phys = _table(rows, base + ".2"), _table(rows, base + ".6")
    names, aliases = _table(rows, "1.3.6.1.2.1.31.1.1.1.1"), _table(rows, "1.3.6.1.2.1.31.1.1.1.18")
    types, admin, oper = _table(rows, IF_TYPE_BASE), _table(rows, "1.3.6.1.2.1.2.2.1.7"), _table(rows, "1.3.6.1.2.1.2.2.1.8")
    speeds, low_speeds = _table(rows, "1.3.6.1.2.1.31.1.1.1.15"), _table(rows, base + ".5")
    chassis = _local_chassis(rows)
    out = []
    # one port for each index that has a value in a column, also without ifType (the column ifIndex is not read)
    for key in _numeric_keys({k: None for table in (descr, types, phys, low_speeds, admin, oper, names, speeds, aliases) for k in table}):
        k = str(key)
        row = {"{#IFINDEX}": k}
        _put(row, "{#IFNAME}", _text(names[k]) if k in names else "")
        _put(row, "{#IFDESCR}", _text(descr[k]) if k in descr else "")
        _put(row, "{#IFALIAS}", _text(aliases[k]) if k in aliases else "")
        if k in types:
            _put(row, "{#IFTYPE}", _decode(types[k]))
        if k in phys:
            _put(row, "{#IFMAC}", _binary(phys[k]))
        if k in admin:
            _put(row, "{#IFADMINSTATUS}", _decode(admin[k]))
        if k in oper:
            _put(row, "{#IFOPERSTATUS}", _decode(oper[k]))
        _put(row, "{#IFSPEED}", _speed(speeds.get(k), low_speeds.get(k)))
        row = _with_chassis(row, chassis)
        row["{#TOPOLOGY.TYPE}"] = "port"
        out.append(row)
    return out


def _suffix_key(text: str):
    return tuple(int(x) if x.isdigit() else -1 for x in text.split("."))


LLDP_SYSTEM_CAPABILITIES = ("other", "repeater", "bridge", "wlanAccessPoint", "router", "telephone", "docsisCableDevice", "stationOnly")


def _octets(row: tuple[str, str]) -> bytes | None:
    """The octets of an OCTET STRING cell: a Hex-STRING or BITS (the octets in hex, then the names of the bits), or a STRING (printable bytes); None for another type
    (an INTEGER is not a bit string). The same as bytes() of topology_rows.js."""
    if row[0] in ("Hex-STRING", "BITS"):
        out = bytearray()
        for token in re.split(r"[ \t\r\n:]+", row[1].strip()):
            if not token or len(token) > 2 or not all(c in "0123456789abcdefABCDEF" for c in token):
                break
            out.append(int(token, 16))
        return bytes(out)
    if row[0] == "STRING":
        return _unquote(row[1]).encode("latin-1", "replace")
    return None


def _caps_lldp(row: tuple[str, str]) -> str:
    """{#REM_SYS_CAP} (LLD spec 2.14): the names of the set bits of lldpRemSysCapEnabled, space-separated, in bit order (bit 0 is the most significant bit of the
    first octet); "" when no bit is set or the cell is not a bit string."""
    octets = _octets(row)
    if not octets:
        return ""
    return " ".join(name for bit, name in enumerate(LLDP_SYSTEM_CAPABILITIES) if octets[0] & (0x80 >> bit))


def rows_lldp(rows: dict, result: dict | None = None) -> list[dict]:
    """NEIGHBORS from LLDP: one row per lldpRemTable entry; [] when the table is empty or absent. The local port is NOT resolved here (model §6.7.6): the row
    carries the LocalPortNum and the local port id, subtype and description; every lldpRemManAddrTable entry of the neighbor is emitted raw. The one drop
    (LLD spec §4.5): an index of 1 part, or of 4 and more parts; counted in `result["dropped"]` when `result` is given (LLD spec 2.25 §4.3, D56)."""
    chassis = _local_chassis(rows)
    rem, loc = "1.0.8802.1.1.2.1.4.1.1", "1.0.8802.1.1.2.1.3.7.1"
    rem_chassis_type, rem_chassis = _table(rows, rem + ".4"), _table(rows, rem + ".5")
    rem_port_type, rem_port = _table(rows, rem + ".6"), _table(rows, rem + ".7")
    rem_port_desc, rem_sysname = _table(rows, rem + ".8"), _table(rows, rem + ".9")
    rem_sys_cap = _table(rows, rem + ".12")
    rem_sys_desc = _table(rows, rem + ".10")
    loc_port_type, loc_port_id, loc_port_desc = _table(rows, loc + ".2"), _table(rows, loc + ".3"), _table(rows, loc + ".4")
    man_addr = _table(rows, "1.0.8802.1.1.2.1.4.2.1.3")

    suffixes = set()
    for col in (rem_chassis, rem_port, rem_port_desc, rem_sysname, rem_chassis_type, rem_port_type):
        suffixes.update(col)

    def man_addrs(suffix: str) -> str:
        """The entries of this neighbor, any TimeMark: `lldp:<family>.[<length>.]<address octets>`, ordered by that part, then by the whole index."""
        pair = suffix.split(".", 1)[1] + "."
        hits = []
        for key in man_addr:
            tail = key.split(".", 1)[1] if "." in key else ""
            if tail.startswith(pair):
                hits.append((_suffix_key(tail[len(pair):]), _suffix_key(key), tail[len(pair):]))
        return " ".join("lldp:" + h[2] for h in sorted(hits))

    out = []
    for sfx in sorted(suffixes, key=lambda x: (_suffix_key(x if x.count('.') != 1 else '0.' + x)[1:2], _suffix_key(x))):
        parts = sfx.split(".")
        if len(parts) not in (2, 3):
            if result is not None:
                result["dropped"] = result.get("dropped", 0) + 1
            continue                                               # not TimeMark.LocalPortNum.RemIndex or LocalPortNum.RemIndex: dropped, not guessed (LLD spec 2.11, 2.17 §4.5, F14)
        two_part = len(parts) == 2
        if two_part:
            parts = ["0"] + parts                                  # the TimeMark is left out (TP-Link JetStream): read as TimeMark 0, LocalPortNum is the first part (2.17)
        chassis_type = _parse_int(_decode(rem_chassis_type[sfx])) if sfx in rem_chassis_type else 0
        port_type = _parse_int(_decode(rem_port_type[sfx])) if sfx in rem_port_type else 0
        num = parts[1]
        row = {}
        if num.isdigit() and not (num.startswith("0") and len(num) > 1):
            row["{#LOC_PORT_NUM}"] = num
        loc_type = (_parse_int(_decode(loc_port_type[num])) if num in loc_port_type else 0) or 0
        if num in loc_port_id:
            _put(row, "{#LOC_PORT_ID}", _id(loc_port_id[num], loc_type, False))
            _put(row, "{#LOC_PORT_ID_TYPE}", LLDP_PORT_ID_SUBTYPES.get(loc_type, ""))
        _put(row, "{#LOC_PORT_DESC}", _text(loc_port_desc[num]) if num in loc_port_desc else "")
        row["{#SOURCE}"] = "lldp"
        if sfx in rem_chassis:
            _put(row, "{#REM_CHASSIS}", _id(rem_chassis[sfx], chassis_type, True))
            _put(row, "{#REM_CHASSIS_TYPE}", LLDP_CHASSIS_ID_SUBTYPES.get(chassis_type, ""))
        _put(row, "{#REM_MAN_ADDRS}", "" if two_part else man_addrs(sfx))      # a 2-part row gets none (LLD spec 2.17 §4.4)
        _put(row, "{#REM_SYSNAME}", _text(rem_sysname[sfx]) if sfx in rem_sysname else "")
        if sfx in rem_port:
            _put(row, "{#REM_PORT}", _id(rem_port[sfx], port_type, False))
            _put(row, "{#REM_PORT_TYPE}", LLDP_PORT_ID_SUBTYPES.get(port_type, ""))
        _put(row, "{#REM_PORT_DESC}", _text(rem_port_desc[sfx]) if sfx in rem_port_desc else "")
        _put(row, "{#REM_SYS_CAP}", _caps_lldp(rem_sys_cap[sfx]) if sfx in rem_sys_cap else "")
        _put(row, "{#REM_SYS_DESC}", _desc(rem_sys_desc[sfx]) if sfx in rem_sys_desc else "")
        row = _with_chassis(row, chassis)
        row["{#TOPOLOGY.TYPE}"] = "neighbor"
        out.append(row)
    return out


# the anchors of the LLDP source (LLD spec 2.11 §4.4): lldpLocPortTable or lldpRemTable
LLDP_LOC_PORT_TABLE, LLDP_REM_TABLE = "1.0.8802.1.1.2.1.3.7.1", "1.0.8802.1.1.2.1.4.1.1"


# What each rule needs from the walk. A rule is sent only when every OID it reads was walked completely.
RULE_OIDS = {
    RULE_PORTS_KEY: ["1.3.6.1.2.1.2.2.1", "1.3.6.1.2.1.31.1.1.1.1", "1.3.6.1.2.1.31.1.1.1.15", "1.0.8802.1.1.2.1.3.2"],
    RULE_LLDP_KEY: ["1.3.6.1.2.1.2.2.1", "1.3.6.1.2.1.31.1.1.1.1", "1.0.8802.1.1.2.1.3.2", "1.0.8802.1.1.2.1.3.7",
                    "1.0.8802.1.1.2.1.4.1", "1.0.8802.1.1.2.1.4.2"],
}


def _has_table(rows: dict, base: str) -> bool:
    """The walk holds a variable under `base` (the anchor test of the script)."""
    return any(oid == base or oid.startswith(base + ".") for oid in rows)


def rule_value(data: list[dict], mib: str, dropped: int) -> str:
    """The LLD object of a trapper rule (LLD spec §4.3, D56, D81): the rows in `data`, the result of the collection in `topology` (`mib`: found or not_found)."""
    return json.dumps({"data": data, "topology": {"mib": mib, "dropped": dropped}}, separators=(",", ":"), ensure_ascii=False)


def build_rule_values(walk_text: str, failed_oids: dict[str, str] | None = None) -> tuple[dict[str, str], list[str]]:
    """{trapper key: LLD object} for every rule that was collected, and the problems of the rules that were not.
    A rule that failed is absent (failed != empty, FR 5.d); an empty table gives `{"data":[],…}`. The `topology` key says `mib: not_found` when the MIB of the source is
    not in the walk (a rule of push.py has one source; no ifType fails the ports rule) and counts the dropped rows. `failed_oids` are the walks that
    did not complete (timeout, truncated, non-increasing OID, early endOfMibView): a rule that reads one of them is not
    sent, the other rules are."""
    failed_oids = failed_oids or {}
    rows = parse_walk(walk_text)
    if not rows and not failed_oids:
        raise WalkUnusable("the SNMP walk holds no variables (device unreachable or wrong OIDs)")
    values, problems = {}, []
    for key, builder in ((RULE_PORTS_KEY, rows_ports), (RULE_LLDP_KEY, rows_lldp)):
        broken = [f"{oid}: {failed_oids[oid]}" for oid in RULE_OIDS[key] if oid in failed_oids]
        if broken:
            problems.append(f"{key}: " + "; ".join(broken))
            continue
        try:
            if key == RULE_LLDP_KEY:
                result = {}
                data = builder(rows, result)
                present = _has_table(rows, LLDP_LOC_PORT_TABLE) or _has_table(rows, LLDP_REM_TABLE)
                values[key] = rule_value(data, "found" if present else "not_found", result.get("dropped", 0))
            else:
                values[key] = rule_value(builder(rows), "found", 0)
        except WalkUnusable as exc:
            problems.append(f"{key}: {exc}")
    return values, problems


def _oid_tuple(oid: str) -> tuple[int, ...]:
    return tuple(int(x) for x in oid.strip(".").split(".") if x.isdigit())


def check_walk_output(root: str, lines: list[str]) -> None:
    """A walk that ended early is a failure, not the end of the table (topology-3-push-delivery.md "Design rules": failed is not empty):
    the OIDs must strictly increase, and a subtree that returned variables must not end with endOfMibView. An empty
    subtree at the very end of the MIB view answers endOfMibView for the root itself: that is an empty table."""
    previous: tuple[int, ...] | None = None
    in_subtree = 0
    root_t = _oid_tuple(root)
    for line in lines:
        m = re.match(r"^\s*(\.?[0-9][0-9.]*)\s*=\s*(.*)$", line)
        if not m:
            continue
        current = _oid_tuple(m.group(1))
        if "No more variables left in this MIB View" in m.group(2):
            if in_subtree and current != root_t and current[:len(root_t)] == root_t:
                raise SnmpError(f"early endOfMibView after {in_subtree} variable(s) of {root}")
            continue
        if re.match(r"^No Such (Object|Instance)", m.group(2)):
            continue
        if previous is not None and current <= previous:
            raise SnmpError(f"non-increasing OID {m.group(1)} after {'.'.join(map(str, previous))}")
        previous = current
        if current[:len(root_t)] == root_t:
            in_subtree += 1


_NO_VALUE_RECORD = re.compile(r"^\s*\.?[0-9][0-9.]*\s*=\s*(No Such (Instance|Object)|No more variables left in this MIB View)")


def collect_walk(target: str, port: int, community: str, version: str) -> tuple[str, dict[str, str]]:
    """What the template's walk[] item would return (one variable per line) and {oid: why} for every OID whose walk did
    not complete. Raises SnmpError only when the device cannot be reached at all (the first walk times out)."""
    lines: list[str] = []
    failed: dict[str, str] = {}
    tool = "snmpwalk" if version == "1" else "snmpbulkwalk"
    for index, oid in enumerate(CONTRACT_WALK_OIDS):
        cmd = [tool, "-v", version, "-c", community, "-On", "-t", "5", "-r", "1"]
        if tool == "snmpbulkwalk":
            cmd += ["-Cr50"]
        cmd += [f"{target}:{port}", oid]
        try:
            out = subprocess.run(cmd, capture_output=True, timeout=120)
            stdout, stderr = out.stdout.decode("utf-8", errors="replace"), out.stderr.decode("utf-8", errors="replace")
            if out.returncode != 0:
                detail = stderr.strip() or stdout.strip() or f"exit code {out.returncode}"
                raise SnmpError(f"{tool} failed for {oid} against {target}:{port}: {detail}")
            walked = stdout.split("\n")                 # not splitlines(): a value may hold \r, \f or U+2028, and the lines of a value with a raw line feed are joined again below
            if walked and walked[-1] == "":
                walked.pop()
            check_walk_output(oid, walked)
        except (subprocess.TimeoutExpired, FileNotFoundError) as exc:
            if index == 0:
                raise SnmpError(f"{tool} failed for {oid} against {target}:{port}: {exc}") from exc
            failed[oid] = str(exc)
            continue
        except SnmpError as exc:
            if index == 0 and "non-increasing" not in str(exc) and "endOfMibView" not in str(exc):
                raise                                  # the device does not answer at all: nothing to send
            failed[oid] = str(exc)
            continue
        # what the net-snmp tool prints and `walk[]` text does not have (LLD spec §4.1): a record without a value of a missing subtree ("No Such Instance|Object"),
        # and the endOfMibView records ("No more variables left in this MIB View", once per requested variable of a bulk walk). They were used above to find a walk
        # that ended early; they are not part of the text (the parser of this file accepts what Zabbix's parser accepts, and no more)
        lines += [l for l in walked if not _NO_VALUE_RECORD.match(l)]
    return "\n".join(lines), failed




def send_rule_values(zabbix_host: str, values: dict[str, str], collected_at: int, heartbeat_at: int, server: str,
                     port: int, sender_bin: str) -> None:
    """One zabbix_sender call: every collected rule with the time the walk finished (-T), and the heartbeat."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        for key, value in values.items():
            fh.write(f"{zabbix_host}\t{key}\t{collected_at}\t{value}\n")
        fh.write(f"{zabbix_host}\t{HEARTBEAT_KEY}\t{heartbeat_at}\t{heartbeat_at}\n")
        input_path = fh.name
    try:
        result = subprocess.run([sender_bin, "-z", server, "-p", str(port), "-T", "-i", input_path],
                                capture_output=True, text=True, timeout=60)
        output = result.stdout.strip()
        print(output)
        if result.returncode != 0 or "failed: 0" not in output:
            detail = output or result.stderr.strip() or f"(no output, exit code {result.returncode})"
            raise RuntimeError(
                f"zabbix_sender reported a failure sending to Host '{zabbix_host}' - most likely the "
                f"'Topology by push' template (topology.push.* discovery rules and the heartbeat item) is not "
                f"attached to that Host yet; attach it and re-run. zabbix_sender output: {detail}")
    finally:
        os.unlink(input_path)


def run_reporter_rows(cfg: ReporterConfig, args) -> bool:
    """The default transport: contract rows per rule. Nothing is sent for a rule that could not be collected."""
    print(f"--- {cfg.name} ({cfg.snmp_target}:{cfg.snmp_port}) ---")
    values: dict[str, str] = {}
    ok = True
    collected_at = int(time.time())
    try:
        text, failed_oids = collect_walk(cfg.snmp_target, cfg.snmp_port, cfg.snmp_community, cfg.snmp_version)
        collected_at = int(time.time())                       # the time the walk finished
        values, problems = build_rule_values(text, failed_oids)
        for problem in problems:
            print(f"ERROR: nothing sent for {problem}", file=sys.stderr)
            ok = False
    except (SnmpError, WalkUnusable) as exc:
        print(f"ERROR: nothing sent for any rule of reporter '{cfg.name}': {exc}", file=sys.stderr)
        ok = False

    if args.dry_run:
        for key, value in values.items():
            print(f"{key} @{collected_at}: {value}")
        return ok

    try:
        send_rule_values(cfg.zabbix_host, values, collected_at, int(time.time()), args.sender_server,
                         args.sender_port, args.sender_bin)
    except (RuntimeError, OSError) as exc:
        print(f"ERROR: failed to send for reporter '{cfg.name}': {exc}", file=sys.stderr)
        return False

    state = 'OK' if ok else ('PARTIAL' if values else 'FAILED')
    print(f"{state}: sent {len(values)} rule(s) for '{cfg.name}': {', '.join(values) or '-'} (+ heartbeat).")
    return ok


# ---- zabbix_sender ----



def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", help="reporters JSON file (see reporters.example.json)")
    parser.add_argument("--reporter", help="only run the reporter with this 'name' from --config")
    parser.add_argument("--name")
    parser.add_argument("--zabbix-host")
    parser.add_argument("--mgmt-ip")
    parser.add_argument("--snmp-target")
    parser.add_argument("--snmp-port", type=int, default=161)
    parser.add_argument("--snmp-community", default="public")
    parser.add_argument("--snmp-version", default="2c")
    parser.add_argument("--dry-run", action="store_true", help="print what would be sent, don't send")
    parser.add_argument("--sender-server", default=os.environ.get("ZABBIX_SENDER_SERVER", "127.0.0.1"))
    parser.add_argument("--sender-port", type=int, default=int(os.environ.get("ZABBIX_SENDER_PORT", "10051")))
    parser.add_argument("--sender-bin", default=os.environ.get("ZABBIX_SENDER_BIN", ZABBIX_SENDER_BIN))
    args = parser.parse_args()

    if args.config:
        reporters = load_reporters(args.config)
        if args.reporter:
            reporters = [r for r in reporters if r.name == args.reporter]
            if not reporters:
                print(f"No reporter named '{args.reporter}' in {args.config}", file=sys.stderr)
                return 1
    elif args.name:
        reporters = [ReporterConfig(
            name=args.name, zabbix_host=args.zabbix_host or args.name, mgmt_ip=args.mgmt_ip,
            snmp_target=args.snmp_target, snmp_port=args.snmp_port,
            snmp_community=args.snmp_community, snmp_version=args.snmp_version,
        )]
    else:
        parser.error("either --config or --name/--snmp-target is required")
        return 1

    ok = True
    for cfg in reporters:
        ok = run_reporter_rows(cfg, args) and ok

    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
