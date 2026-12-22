#!/bin/bash
# D109 (task 215): a frozen tool of the PHP-run era. It starts the PHP worker (`ingest.php --worker`); the runs of the topology are the C run of the server. It stays as the record of how it was checked; it is not run any more and it is not changed (README rule 8).
# topology-worker.sh — the worker of the topology reconciliation on this VM (task 159 part 6): start | stop | status. Not a service (as the lab's server and proxy: no systemd, no cron): start it
# by hand, stop it by hand. The worker polls the run row, starts a run when a request waits (model 2.146 §6.1); Zabbix server makes the requests (TopologyRunPeriod, a snapshot with new rows).
# Options of the worker for a short try on the lab: TOPOLOGY_WORKER_OPTS="--worker-poll 2 --worker-min-interval 20". Log: /tmp/topology-worker.log (tmpfs: gone after a reboot).
here=$(cd "$(dirname "$0")" && pwd)
ingest="$here/../../discovery/ingest.php"
pidfile=/tmp/topology-worker.pid
log=/tmp/topology-worker.log
case "${1:-status}" in
	start)
		if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then echo "already running: $(cat "$pidfile")"; exit 0; fi
		# shellcheck disable=SC2086
		nohup php "$ingest" --worker ${TOPOLOGY_WORKER_OPTS:-} >> "$log" 2>&1 &
		echo $! > "$pidfile"; echo "started: $!  (log $log)" ;;
	stop)
		if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
			kill -TERM "$(cat "$pidfile")"
			for _ in $(seq 1 600); do kill -0 "$(cat "$pidfile")" 2>/dev/null || break; sleep 1; done
			kill -0 "$(cat "$pidfile")" 2>/dev/null && { echo "still running (a run works; SIGTERM stops the worker between runs)"; exit 1; }
			rm -f "$pidfile"; echo stopped
		else echo "not running"; rm -f "$pidfile"; fi ;;
	status)
		if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then echo "running: $(cat "$pidfile")"; else echo "not running"; fi ;;
	*) echo "usage: $0 start|stop|status" >&2; exit 2 ;;
esac
