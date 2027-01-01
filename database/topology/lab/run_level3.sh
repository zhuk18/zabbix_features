#!/bin/bash
# Level 3, the full check (task 216 part 4; README-tests.md "Levels"): one command, one line with the result and the seconds per item.
# Needs ZBX_TOKEN, the server of the lab with StartTopologyProcessor=1, nothing else running on this Zabbix, and the corpus. Leaves R1 up as `labsim run R1 --reset` and `up R1` make it.
# Usage: run_level3.sh [--disable-extra] [--core] <database user> [log directory]      WITH_B1=1 adds B1-300 (a task that changes the run)
# --core: the run over the corpus takes the walks of stands/corpus/core.txt only, not every walk (task 242).
# Task 229 (D131 item 10): it stops at its start when a monitored host with a topology template is not part of a stand (lab_guard.py names the rule) and names the hosts;
# --disable-extra disables them through the API for the run and enables them again at the end, also when the run fails or is stopped.
# Exit status 0: every item passed.
here=$(cd "$(dirname "$0")" && pwd)
cd "$here" || exit 2
disable_extra=0
core=()
args=()
for a in "$@"; do
	if [ "$a" = --disable-extra ]; then disable_extra=1; elif [ "$a" = --core ]; then core=(--core); else args+=("$a"); fi
done
set -- "${args[@]}"
user=${1:?usage: $0 [--disable-extra] [--core] <database user> [log directory]}
logs=${2:-/tmp/topology-level3}
py=${LABPY:-$HOME/work/labenv/bin/python}
[ -x "$py" ] || { echo "the lab python does not exist: $py (LABPY)" >&2; exit 2; }
[ -n "${ZBX_TOKEN:-}" ] || { echo "ZBX_TOKEN is not set" >&2; exit 2; }
mkdir -p "$logs" || exit 2
. "$here/lock.sh"
lab_lock_take "run_level3.sh"        # task 236: the lab has one owner; the `labsim` calls below are the same owner's
if [ $disable_extra = 1 ]; then
	trap '"$py" lab_guard.py enable; lab_lock_release' EXIT
	trap 'exit 130' INT TERM
	"$py" lab_guard.py disable || exit 2
else
	trap lab_lock_release EXIT
	trap 'exit 130' INT TERM
	"$py" lab_guard.py check || exit 2
fi
office=stands/office/lab-office.yaml
status=0
t_all=$(date +%s)

item() {   # item <name> <command ...>
	local name=$1 t rc
	shift
	t=$(date +%s)
	"$@" >"$logs/$name.log" 2>&1
	rc=$?
	printf '%-14s %-4s %5d s\n' "$name" "$([ $rc = 0 ] && echo pass || echo FAIL)" $(( $(date +%s) - t ))
	[ $rc = 0 ] || status=1
}

down() {   # every stand down: `labsim` refuses to start one beside another
	local lab
	for lab in "" "--lab $office" "--lab stands/office-demo/lab-office-demo.yaml"; do
		"$py" -m labsim $lab down >/dev/null 2>&1
	done
}

r1() {
	down
	"$py" -m labsim --lab $office run R1 --reset --timeout 300 && "$py" -m labsim --lab $office up R1
}

echo "level 3 start $(date +%T), logs in $logs"
item R1-reset r1
item harness env FENCE_CHECK=1 ../run_php_tests.sh "$user"
down
item D1 "$py" expected_check.py D1 --run
for s in S8:4 S9:1 S10:3 S12:4 S13:1; do
	item "${s%:*}" "$py" expected_check.py "${s%:*}" --run --step "${s#*:}"
done
item S14 "$py" expected_check.py S14 --run
item S15 "$py" expected_check.py S15 --run
item decisions "$py" expected_check.py decisions --run
item corpus-rows "$py" corpus_rows_check.py
down
item corpus-run "$py" corpus_run_check.py "${core[@]}"
item C1-one-walk "$py" expected_check.py corpus --run --files moxa-awk_4131a      # the path walk -> simulator -> poller -> preprocessing -> LLD
[ "${WITH_B1:-}" != 1 ] || item B1 "$py" expected_check.py B1 --run
item R1-restore r1
echo "level 3 end $(date +%T), $(( $(date +%s) - t_all )) s, $([ $status = 0 ] && echo passed || echo FAILED)"
exit $status
