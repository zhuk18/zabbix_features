#!/bin/bash
# The web panel of the lab stands (task 237 part 5): start | stop | status. Run from anywhere; the panel runs from database/topology/lab/.
#   ZBX_TOKEN=... [LABPANEL_PASSWORD=...] panel/start.sh start [--listen ADDRESS] [--port N]
# Without LABPANEL_PASSWORD it binds to 127.0.0.1 only. The token and the password come from the environment and are never written to a file. Log: run/panel/panel.log (the log of the
# server itself; the jobs are in run/panel/jobs/).
here=$(cd "$(dirname "$0")/.." && pwd)
py=${LABPY:-$HOME/work/labenv/bin/python}
dir=$here/run/panel
pidfile=$dir/panel.pid
running() { [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; }
case "${1:-status}" in
	start)
		shift
		[ -x "$py" ] || { echo "the lab python does not exist: $py (LABPY)" >&2; exit 2; }
		running && { echo "already running: $(cat "$pidfile")"; exit 0; }
		mkdir -p "$dir"
		( cd "$here" && exec nohup "$py" -m panel "$@" ) > "$dir/panel.log" 2>&1 &      # exec: the pid below is the panel's own
		echo $! > "$pidfile"
		sleep 1
		running && { cat "$dir/panel.log"; echo "started: $(cat "$pidfile")"; } || { cat "$dir/panel.log"; rm -f "$pidfile"; exit 1; } ;;
	stop)
		running || { echo "not running"; rm -f "$pidfile"; exit 0; }
		kill "$(cat "$pidfile")"; rm -f "$pidfile"; echo stopped ;;
	status)
		running && echo "running: $(cat "$pidfile")" || echo "not running" ;;
	*) sed -n 2,6p "$0"; exit 2 ;;
esac
