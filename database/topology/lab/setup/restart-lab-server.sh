#!/bin/bash
# build the tree and restart the lab server that runs from this folder. The server is found by its command line (the main process of `zabbix_server -f -c <this folder>/zabbix_server.conf`),
# not only by server.pid, which is stale after a restart by hand (server/050 part 7, D142 item 6; server/048: the pid file held another pid, the new server found the lock of the old one and exited)
DIR=$(cd "$(dirname "$0")" && pwd)
cd /home/zhuk/work/zabbix_features || exit 2
database/topology/lab/setup/build_server.sh > "$DIR/build.log" 2>&1 || { tail -20 "$DIR/build.log"; exit 1; }
P=$(pgrep -of "zabbix_server -f -c $DIR/zabbix_server.conf")
if [ -z "$P" ]; then
	P=$(cat "$DIR/server.pid" 2>/dev/null)
	ps -o cmd= -p "$P" 2>/dev/null | grep -q zabbix_server || P=""
fi
[ -n "$P" ] && kill "$P"
for i in $(seq 90); do [ -e /tmp/zabbix_server.pid ] || break; read -t 1 <> <(:); done
if [ -e /tmp/zabbix_server.pid ]; then echo "the old server did not stop (pid $P): not started"; exit 1; fi
nohup sbin/zabbix_server -f -c "$DIR/zabbix_server.conf" > "$DIR/server.out" 2>&1 &
echo $! > "$DIR/server.pid"
read -t 8 <> <(:)
ps -o pid= -p "$(cat "$DIR/server.pid")" >/dev/null && echo "server restarted (pid $(cat "$DIR/server.pid"))"
