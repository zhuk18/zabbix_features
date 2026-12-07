#!/bin/bash
# server/004 part 1: build zabbix_topology_probe against the static libraries of this tree's server build (run `make` at the top first).
set -e
here=$(cd "$(dirname "$0")" && pwd); cd "$here/../.."
. pkg/zbxtopodb/env.sh
go build -o "$here/zabbix_topology_probe" ./cmd/zabbix_topology_probe
echo "built $here/zabbix_topology_probe"
