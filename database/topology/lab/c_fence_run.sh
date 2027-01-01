#!/bin/bash
# task 240_fix item 5: c_fence_check.py needs a server built with the failpoint (-DZBX_TOPOLOGY_PROCESSOR_DEBUG). This builds it in place, runs the check and ALWAYS puts the normal binary back and
# starts the server again (also when the check or the build fails). It stops the zabbix_server of this machine. Needs ZBX_TOKEN and a stand up (R1). Exit code: that of the check.
# CHECK=lost_lock_check.py: the other check that needs this server (task 260); it empties the topology tables, so it needs no stand.
set -u
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../../.." && pwd)
# the lab's own server configuration (StartTopologyProcessor=1; the file in conf/ keeps the default 0, lab/ENVIRONMENT.md)
# LAB_SERVER_CONF: the configuration file of the lab server where it is kept elsewhere (an absolute path)
conf=${LAB_SERVER_CONF:-database/topology/lab/run/zabbix_server.conf}
[ -f "$conf" ] || [ -f "$root/$conf" ] || conf=conf/zabbix_server.conf
out=${1:-$(mktemp -d)}
py=${LABPY:-$HOME/work/labenv/bin/python}

stop_server() {
	pkill -TERM -x zabbix_server
	for _ in $(seq 120); do pgrep -x zabbix_server >/dev/null || return 0; sleep 1; done
	echo "the server does not stop" >&2
	return 1
}

build() {   # build [extra CFLAGS]: the object of the topology processor is built again, then the server is linked
	local flags
	touch "$root/src/zabbix_server/topology/topology_processor.c"
	if [ -n "${1:-}" ]; then
		flags=$(make -C "$root/src/zabbix_server" -pn 2>/dev/null | sed -n 's/^CFLAGS = //p' | head -1)
		make -C "$root" -j4 CFLAGS="$flags $1" >"$out/build.log" 2>&1
	else
		make -C "$root" -j4 >"$out/build.log" 2>&1
	fi
}

# (where sbin/zabbix_server is a link to the built file, there is nothing to copy and `cp` would refuse)
install() { [ "$root/src/zabbix_server/zabbix_server" -ef "$root/sbin/zabbix_server" ] || cp "$root/src/zabbix_server/zabbix_server" "$root/sbin/zabbix_server"; }
install_and_start() { stop_server && install && (cd "$root" && ./sbin/zabbix_server -c "$conf"); }

restore() {
	build && install_and_start && echo "the normal server is built, installed and started again" || { echo "RESTORE OF THE NORMAL SERVER FAILED, see $out/build.log" >&2; exit 2; }
}

mkdir -p "$out"
trap restore EXIT
build -DZBX_TOPOLOGY_PROCESSOR_DEBUG || { echo "the build with the failpoint failed, see $out/build.log" >&2; exit 2; }
install_and_start || exit 2
sleep 30      # the configuration cache of the server
CF_SERVER_ROOT=$root CF_SERVER_CONF=$conf "$py" "$here/${CHECK:-c_fence_check.py}" "$out"
