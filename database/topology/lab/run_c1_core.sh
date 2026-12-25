#!/bin/bash
# The C1 part of level 3 (README-tests.md, task 135): the `C1-core` walks (stands/corpus/core.txt, 48 walks, about 30 minutes), compared with stands/corpus/baseline-core.json.
# The corpus stand needs the office stand down, so the script takes it down first and restores R1 at the end (`run R1 --reset`, `up R1`: about 5 minutes more).
# Usage: run_c1_core.sh [full]     `full`: every walk (128, about 75 minutes) against baseline.json instead (the night run; when a task changes the template script, the normalization
#                                  or the local port and identity rules, and before a release of the specs)
# A foreign enabled host on a walk address stops the run before the first walk (labsim c1 exit code 2, task 198), R1 is restored all the same.
# Exit status 0: no difference from the baseline; 1: a difference (printed), a walk that did not run ok, or R1 not restored.
here=$(cd "$(dirname "$0")" && pwd)
cd "$here" || exit 2
# The lab python: the venv of requirements.txt that README.md "Setup" makes (task 198). On another machine make it as the README says, or point LABPY at yours.
py=${LABPY:-$HOME/work/labenv/bin/python}
if [ ! -x "$py" ]; then
	echo "the lab python does not exist: $py (the venv of lab/requirements.txt, README.md \"Setup\"); make it as the README says or set LABPY" >&2
	exit 2
fi
if ! "$py" -c 'import yaml, mysql.connector' >/dev/null 2>&1; then
	echo "the lab python $py has no PyYAML or mysql-connector: pip install -r lab/requirements.txt in that venv, or set LABPY" >&2
	exit 2
fi
# The login of the page checks is read from ZBX_UI_USER / ZBX_UI_PASSWORD; on a machine that has ZABBIX_UI_USER / ZABBIX_UI_PASS (report server/016) they are used when the first two are not set.
# The values are never printed; a message names the variable that is missing. C1 itself does not log in to the page: it uses ZBX_TOKEN.
[ -n "${ZBX_UI_USER:-}" ] || { [ -z "${ZABBIX_UI_USER:-}" ] || export ZBX_UI_USER=$ZABBIX_UI_USER; }
[ -n "${ZBX_UI_PASSWORD:-}" ] || { [ -z "${ZABBIX_UI_PASS:-}" ] || export ZBX_UI_PASSWORD=$ZABBIX_UI_PASS; }
[ -z "${ZBX_UI_USER:-}" ] || [ -n "${ZBX_UI_PASSWORD:-}" ] || echo "ZBX_UI_PASSWORD is not set (nor ZABBIX_UI_PASS): the page checks will not log in" >&2
[ -n "${ZBX_UI_USER:-}" ] || [ -z "${ZBX_UI_PASSWORD:-}" ] || echo "ZBX_UI_USER is not set (nor ZABBIX_UI_USER): the page checks will not log in" >&2
if [ "${1:-}" = full ]; then opt=""; else opt="--core"; fi
office=stands/office/lab-office.yaml
status=0
. "$here/lock.sh"
lab_lock_take "run_c1_core.sh"
trap lab_lock_release EXIT
trap 'exit 130' INT TERM
echo "C1${opt:+-core} start $(date +%T)"
"$py" -m labsim --lab $office down >/dev/null 2>&1
"$py" -m labsim c1 run $opt; rc=$?
[ $rc -eq 0 ] || status=1
diff_lines=
if [ $rc -eq 2 ]; then
	status=2          # the run did not start (a foreign host on a walk address, no database ...): the result file is an old one, so it is not compared
else
	diff_lines=$("$py" -m labsim c1 compare $opt)
	if [ -n "$diff_lines" ]; then echo "$diff_lines"; status=1; fi
fi
echo "C1${opt:+-core} end $(date +%T), difference lines: $(printf '%s' "$diff_lines" | grep -c .)"
"$py" -m labsim --lab $office run R1 --reset --timeout 120 >/dev/null 2>&1 && "$py" -m labsim --lab $office up R1 >/dev/null 2>&1 || { echo "R1 NOT restored"; status=1; }
exit $status
