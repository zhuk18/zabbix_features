# server/004: the cgo link flags of the topology process: the static libraries of this tree's server build (run `make` at the top first).
# Use: `. pkg/zbxtopodb/env.sh` from src/go, then `go build` or `go test`. The group makes the order of the archives irrelevant; the external
# libraries are those of SERVER_LIBS of src/zabbix_server/Makefile (MySQL build).
_top=$(cd "$(dirname "${BASH_SOURCE:-$0}")/../../../.." 2>/dev/null && pwd)
[ -f "$_top/src/libs/zbxdb/libzbxdb.a" ] || _top=$(cd ../.. && pwd)
_L=$_top/src/libs
_archives=""
for _l in ${TOPOLOGY_LIBS:-zbxcfg zbxdb zbxdbschema zbxvault zbxkvs zbxlog zbxcommon zbxstr zbxnum zbxtime zbxalgo zbxjson zbxnix zbxthreads zbxmutexs zbxcurl zbxhttp zbxcrypto zbxhash zbxprof zbxip zbxregexp zbxshmem zbxvariant}; do
	_archives="$_archives $_L/$_l/lib$_l.a"
done
export CGO_LDFLAGS="-Wl,--start-group $_archives -Wl,--end-group -L/usr/lib/x86_64-linux-gnu -lmysqlclient -lz -lzstd -lssl -lcrypto -lresolv -lm -lpcre2-8 -lpthread -lcurl"
export CGO_ENABLED=1
