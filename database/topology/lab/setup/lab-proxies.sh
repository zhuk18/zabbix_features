#!/bin/bash
# lab-proxies.sh — two active Zabbix proxies with SQLite on this VM for the lab (lab spec §4.1 `proxy`, §9 M1; task 183 part 1). Not a service: start them by hand, stop them by hand.
#   lab-proxies.sh build            build zabbix_proxy with SQLite from this tree into ~/work/proxybuild (the main build of the tree is MySQL, one DB library per build)
#   lab-proxies.sh create           make the proxies lab-proxy-a and lab-proxy-b in the server (API, needs ZBX_TOKEN)
#   lab-proxies.sh start [a|b]      start both (or one); each has its own conf file and SQLite file in lab/run/proxies/; waits until it is running
#   lab-proxies.sh stop [a|b]       stop (SIGTERM, waits)
#   lab-proxies.sh status           running or not, with the pid
#   lab-proxies.sh remove           stop both, delete the proxies from the server, delete the files
# The proxies (active, no TLS): lab-proxy-a on 10062, lab-proxy-b on 10063; log lab/run/proxies/<name>.log. The old MySQL proxy of task 128 (lab-proxy.sh, 10061) is a different one.
here=$(cd "$(dirname "$0")" && pwd)
build=${LAB_PROXY_BUILD:-$HOME/work/proxybuild}
bin=$build/src/zabbix_proxy/zabbix_proxy
dir=$(cd "$here/.." && pwd)/run/proxies
sock=/tmp/lab_proxies_sock   # a unix socket path has at most 107 characters: the lab folder is too deep for it
declare -A port=([a]=10062 [b]=10063)
api() { curl -s -H 'Content-Type: application/json-rpc' -H "Authorization: Bearer $ZBX_TOKEN" -d "{\"jsonrpc\":\"2.0\",\"method\":\"$1\",\"params\":$2,\"id\":1}" "${ZBX_URL:-http://localhost/zabbix/ui/api_jsonrpc.php}"; }
pick() { [ -n "$1" ] && echo "$1" || echo "a b"; }
running() { [ -f "$dir/lab-proxy-$1.pid" ] && kill -0 "$(cat "$dir/lab-proxy-$1.pid")" 2>/dev/null; }
# task 236: the lab has one owner; what changes the proxies (the lab hosts) takes the lock for its run (a caller of the same owner keeps its own)
case "$1" in create|start|stop|remove)
	py=${LABPY:-$HOME/work/labenv/bin/python}; lab_dir=$here/..
	. "$here/../lock.sh"; lab_lock_take "$(basename "$0") $1"; trap lab_lock_release EXIT ;;
esac
case "$1" in
build)
	repo=$(cd "$here/../../../.." && pwd)
	mkdir -p "$build"
	rsync -a --exclude=.git --exclude='*.o' --exclude='*.a' --exclude='*.lo' --exclude='*.la' --exclude=.libs --exclude=.deps "$repo/" "$build/"
	cd "$build" && { make distclean >/dev/null 2>&1; ./configure --enable-proxy --with-sqlite3 --with-libcurl --with-net-snmp --with-libxml2 --prefix="$build/inst" >configure.out 2>&1 && make -j"$(nproc)" >make.out 2>&1; } || { echo "build failed, see $build/*.out"; exit 1; }
	"$bin" -V | head -1 ;;
create)
	[ -n "$ZBX_TOKEN" ] || { echo "ZBX_TOKEN is needed"; exit 2; }
	for n in $(pick); do
		api proxy.get "{\"filter\":{\"name\":[\"lab-proxy-$n\"]},\"output\":[\"proxyid\"]}" | grep -q proxyid || api proxy.create "{\"name\":\"lab-proxy-$n\",\"operating_mode\":0}"
	done ;;
start)
	[ -x "$bin" ] || { echo "no $bin: run '$0 build'"; exit 1; }
	mkdir -p "$dir"
	for n in $(pick "$2"); do
		running "$n" && { echo "lab-proxy-$n running"; continue; }
		mkdir -p "$sock/$n"
		cat > "$dir/lab-proxy-$n.conf" <<CONF
Server=127.0.0.1
Hostname=lab-proxy-$n
LogFile=$dir/lab-proxy-$n.log
PidFile=$dir/lab-proxy-$n.pid
DBName=$dir/lab-proxy-$n.db
ListenPort=${port[$n]}
Timeout=4
ProxyConfigFrequency=10
DataSenderFrequency=1
StatsAllowedIP=127.0.0.1
SocketDir=$sock/$n
CONF
		"$bin" -c "$dir/lab-proxy-$n.conf" || { tail -5 "$dir/lab-proxy-$n.log"; exit 1; }
		for i in $(seq 1 30); do running "$n" && break; sleep 1; done
		echo "lab-proxy-$n started pid $(cat "$dir/lab-proxy-$n.pid")"
	done ;;
stop)
	for n in $(pick "$2"); do
		running "$n" || { echo "lab-proxy-$n not running"; continue; }
		kill "$(cat "$dir/lab-proxy-$n.pid")"
		for i in $(seq 1 60); do running "$n" || break; sleep 1; done
		running "$n" && { echo "lab-proxy-$n still running"; exit 1; }
		echo "lab-proxy-$n stopped"
	done ;;
status)
	for n in a b; do running "$n" && echo "lab-proxy-$n running pid $(cat "$dir/lab-proxy-$n.pid")" || echo "lab-proxy-$n not running"; done ;;
remove)
	"$0" stop
	[ -n "$ZBX_TOKEN" ] || { echo "ZBX_TOKEN is needed"; exit 2; }
	for n in a b; do
		ids=$(api proxy.get "{\"filter\":{\"name\":[\"lab-proxy-$n\"]},\"output\":[\"proxyid\"]}" | grep -o '"proxyid":"[0-9]*"' | grep -o '[0-9]*')
		[ -z "$ids" ] || api proxy.delete "[\"$ids\"]"
	done
	rm -rf "$dir" "$sock" ;;
*) sed -n 2,10p "$0"; exit 2 ;;
esac
