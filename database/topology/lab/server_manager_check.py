#!/usr/bin/env python3
"""Repeat the safe, user-run C-skeleton check from server/007.

Requires a Zabbix API token in ZBX_TOKEN, a server running with
StartTopologyProcessor=1, and local mysql CLI access as `zabbix`. Reads and
writes only database `zabbix`; it never addresses the `zbx` database.

The remaining failpoint, lock-race, HA, and operator-wait cases require
controlled server restarts or concurrent actions and are documented in the
007 report as manual lab checks.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

URL = os.environ.get("ZBX_URL", "http://localhost/zabbix/ui/api_jsonrpc.php")
TOKEN = os.environ.get("ZBX_TOKEN")
TIMEOUT = int(os.environ.get("TOPOLOGY_PROCESSOR_CHECK_TIMEOUT", "180"))


def api(method, params):
    payload = json.dumps({"jsonrpc": "2.0", "method": method, "params": params, "id": 1}).encode()
    request = urllib.request.Request(URL, payload, {
        "Content-Type": "application/json-rpc", "Authorization": "Bearer " + TOKEN
    })
    with urllib.request.urlopen(request, timeout=30) as response:
        answer = json.load(response)
    if "error" in answer:
        raise RuntimeError(f"{method}: {answer['error']}")
    return answer["result"]


def sql(query):
    result = subprocess.run(
        ["mysql", "--batch", "--skip-column-names", "-uzabbix", "--database=zabbix", "-e", query],
        check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def run_state():
    return api("topologyrun.get", {"output": "extend", "selectSummary": "extend"})


def topology_counts():
    tables = sql("SHOW TABLES LIKE 'topo\\_%'").splitlines()
    counts = {}
    for table in tables:
        if not re.fullmatch(r"topo_[A-Za-z0-9_]+", table):
            raise RuntimeError(f"unexpected topology table name: {table!r}")
        counts[table] = int(sql(f"SELECT COUNT(*) FROM `{table}`"))
    return counts


def main():
    if not TOKEN:
        print("ZBX_TOKEN is required; set it in the environment, not in this script.", file=sys.stderr)
        return 2

    db_name = sql("SELECT DATABASE()")
    if db_name != "zabbix":
        raise RuntimeError(f"database safety guard failed: connected to {db_name!r}")

    before = run_state()
    if before["status"] in ("1", "2"):
        raise RuntimeError("a run is already requested or running; refusing to overlap executors")
    counts_before = topology_counts()
    started = time.time()
    api("topologyrun.request", {})

    after = before
    deadline = started + TIMEOUT
    while time.time() < deadline:
        time.sleep(2)
        after = run_state()
        if after["status"] == "3" and int(after["finished_at"]) >= int(started):
            break
        if after["status"] in ("4", "5"):
            raise RuntimeError(f"run ended with API status {after['status']}: {after.get('error', '')}")
    else:
        raise TimeoutError(f"topologyrun.get did not report done within {TIMEOUT}s")

    counts_after = topology_counts()
    assert after.get("started_reason") == "user", after
    assert after.get("summary", {}).get("executor") == "c-skeleton", after
    assert counts_after == counts_before, (counts_before, counts_after)
    executor_seen = int(sql("SELECT executor_seen_at FROM topo_run WHERE id=1"))
    assert time.time() - executor_seen < 30, f"executor_seen_at is stale: {executor_seen}"

    print("PASS check 2: user request completed through the C skeleton")
    print("PASS summary executor: c-skeleton")
    print("PASS topo_* row counts unchanged")
    print("PASS executor_seen_at fresh")
    print(f"Duration: {time.time() - started:.2f}s")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"FAIL: {error}", file=sys.stderr)
        sys.exit(1)
