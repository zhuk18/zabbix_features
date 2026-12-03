#!/bin/sh
# server/004 part 1: build zabbix_topology_probe against the static libraries of this tree's server build (run `make` at the top first).
# LIBS = the libraries of the C layer; the group makes the order of the archives irrelevant. The external libraries are SERVER_LIBS of src/zabbix_server/Makefile.
set -e
here=$(cd "$(dirname "$0")" && pwd); top=$(cd "$here/../../../.." && pwd); L=$top/src/libs
LIBS=${LIBS:-"zbxcfg zbxdb zbxdbschema zbxvault zbxkvs zbxlog zbxcommon zbxstr zbxnum zbxtime zbxalgo zbxjson zbxnix zbxthreads zbxmutexs zbxcurl zbxhttp zbxcrypto zbxhash zbxprof zbxip zbxregexp zbxshmem zbxvariant"}
archives=""
for l in $LIBS; do archives="$archives $L/$l/lib$l.a"; done
export CGO_LDFLAGS="-Wl,--start-group $archives -Wl,--end-group -L/usr/lib/x86_64-linux-gnu -lmysqlclient -lz -lzstd -lssl -lcrypto -lresolv -lm -lpcre2-8 -lpthread -lcurl"
cd "$top/src/go" && go build -o "$here/zabbix_topology_probe" ./cmd/zabbix_topology_probe
echo "built $here/zabbix_topology_probe"
