#!/bin/bash
# The common run of every topology test that can run on the lab VM (task 046): the PHP tests (each in its own freshly created MySQL database), then the Python tests, the JS rule tests,
# the step golden tests, the lab unit tests, the checks on the lab state and the API tests of the frontend.
# The list of what is NOT in this run, and why, is in README-tests.md next to this file.
# The run of the topology is the C run of the server (D109): it is checked by lab/expected_check.py (section 5a). The tests of the PHP run were removed by task 241 (README-tests.md).
#
# Usage: run_php_tests.sh [--only <areas>] [--list] <database user> [password]     (MySQL on localhost; creates and drops topo_t_* databases)
#   --only a,b   run only the tests of these areas (task 119 section 0a; the areas and what is in each are in README-tests.md, `--list` prints the area of every test); no --only: every test
#   LABPY=<python with PyYAML and mysql-connector>   default ~/work/labenv/bin/python (lab unit tests, corpus converter test)
#   PHPUNIT=<phpunit 8.5 phar>                       default ~/work/tools/phpunit-8.5.phar (the API tests; skipped when absent)
#   ZBX_UI_USER, ZBX_UI_PASSWORD                     the login of the frontend for the checks of the real page (skipped when not set; never written to a file)
# Exit status 0 when no test failed. A test that needs a state the lab does not have is SKIPPED with its reason (it does not fail the run and is not hidden: see the table).
set -u
only=""
list_only=0
while [ $# -gt 0 ]; do
	case $1 in
		--only) only=${2:?--only needs a list of areas}; shift 2 ;;
		--only=*) only=${1#--only=}; shift ;;
		--list) list_only=1; shift ;;
		*) break ;;
	esac
done
user=${1:-}
[ -n "$user" ] || [ $list_only = 1 ] || { echo "usage: $0 [--only <areas>] [--list] <database user> [password]" >&2; exit 2; }
password=${2:-}
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
export MYSQL_PWD=$password
failed=0
labpy=${LABPY:-$HOME/work/labenv/bin/python}
phpunit=${PHPUNIT:-$HOME/work/tools/phpunit-8.5.phar}
results=$(mktemp)
# task 236: the lab has one owner; the checks below change the lab and the topo_* tables. A caller of the same owner (run_level3.sh) keeps its lock.
py=$labpy; lab_dir=$here/lab
. "$here/lab/lock.sh"
[ $list_only = 1 ] || lab_lock_take "run_php_tests.sh"
# the legend state of Admin (the page checks toggle it): saved at the start, put back at the end, also after a failure (task 100 §4)
# task 161 (D46 item 4): the page checks log in as ZBX_UI_USER, a second Super admin, so the rows they write are of that user, not of Admin
ui_user=${ZBX_UI_USER:-Admin}; ui_user=${ui_user//\'/}
legend_row="idx = 'web.topology.legend.collapsed' AND userid = (SELECT userid FROM users WHERE username = '$ui_user')"
legend_saved=$(mysql -N -u"$user" zabbix -e "SELECT value_int FROM profiles WHERE $legend_row" 2>/dev/null)
restore_legend() {
	if [ -n "$legend_saved" ]; then
		mysql -u"$user" zabbix -e "UPDATE profiles SET value_int = $legend_saved WHERE $legend_row" 2>/dev/null
	else
		mysql -u"$user" zabbix -e "DELETE FROM profiles WHERE $legend_row" 2>/dev/null
	fi
}
# the page checks end with Reset, but a failed check leaves rows: the UI user keeps no filter (task 161)
clean_ui_user_rows() {
	[ -n "${ZBX_UI_USER:-}" ] && [ "$ui_user" != Admin ] || return 0
	mysql -u"$user" zabbix -e "DELETE FROM profiles WHERE userid = (SELECT userid FROM users WHERE username = '$ui_user') AND (idx LIKE 'web.topology.filter.%' OR idx LIKE 'web.topology.snapshots.%')" 2>/dev/null
}
start_all=$(date +%s)

# the areas of a test (task 119 section 0a): a test is in the areas that its name matches; a test with no area of its own is in `other`. `slow` marks a test that took 45 s or more in
# the full run 502 (README-tests.md); `page` is every check of the real page (browser).
areas_of() {
	local a=""
	case "$1" in
		*"Bind to interface"*|*bind_check*) a="bind" ;;
		*manual_device_check*|*"manual Device"*) a="manual" ;;
		*test_junction*|*"Junction projection"*|*junction_check*|*junction_convert*|*"Convert to device"*) a="junction" ;;
		*test_topology_type_form*|*test_zabbix_links*|*test_contract_tables*|*test_host_name*|*test_json_compare*|*test_json_conditions*|*test_run_*|*test_port_*|*test_far_*) a="ingest" ;;
		*test_device_link*|*test_contradiction_rule*|*test_topology_model*) a="links" ;;
		*test_identity*|*test_addresses*|*test_decision*|*test_device_class*) a="identity" ;;
		*step_golden*|*test_dialog_value*|*lld_js*|*test_push*|*device_rows_check*|*test_snapshot_clock*|*test_snapshot_result*|*test_template_built*|*c_unit_check*) a="native" ;;
		lab/*|corpus/*) a="lab" ;;
		ui/tests/*) a="api" ;;
		*offline_context_check*|*test_topology_graph.js*|*test_find_device*|*test_speed_mismatch*|*test_node_label*|*test_leaf_groups*|*test_hop_scope*|*test_freshness*|*test_lazy_host_nodes*|*test_agent_interface_keys*|*test_panel_title*) a="view" ;;
		page*|*page_shot*|*_check.py*|*nolink_host*) a="page" ;;
		*) a="other" ;;
	esac
	case "$1" in
		*"lab/php/lastrun_http"*|page*|*_check.py) case " $a " in *" page "*) ;; *) a="$a page" ;; esac ;;
	esac
	case "$1" in
		*proxy_check*|*"deterministic first layout"*|*"one header for the graph"*|*"page escaping"*|*"Bind to interface by name"*|*device_rows_check*|*test_snapshot_clock*|*test_snapshot_result*|*"panel of SW12"*|*"selection after Apply"*) a="$a slow" ;;
	esac
	echo "$a"
}
selected() {   # selected <test name>: 0 when the test is in the run
	local a x o
	[ -z "$only" ] && return 0
	a=$(areas_of "$1")
	for o in ${only//,/ }; do
		for x in $a; do [ "$x" = "$o" ] && return 0; done
	done
	return 1
}
if [ $list_only = 1 ]; then
	{ grep -oE '(discovery/(lld_js/|step_golden/)?|lab/php/|lab/prototype_api/|ui_check_040/|corpus/)[A-Za-z_0-9]*\.(php|py|js)' "$0"; grep -oE '"?(test_[a-z_]+\.(php|js))' "$0" | tr -d '"'; echo "lab/tests (unittest discover)"; echo "ui/tests/api_json/testDiscoveryRule*.php"; } | sed 's#^here/##' | sort -u | while read -r t; do printf '%-60s %s\n' "$t" "$(areas_of "$t")"; done
	exit 0
fi

# Task 155 part 5 (D40 item 5): the checks of the page and of the lab (they read and write the profile of the user through the real page) change the kept filter of the UI user Admin (the rows `web.topology.filter.*` of the table `profiles`, the filter of the graph that Dima keeps) and the
# kept filter of the Snapshots view. The rows of the graph filter are saved before the page checks and written back after them, also when a check fails or the run is stopped (the EXIT trap); the rows of
# the Snapshots filter are deleted (the checks end with Reset: the UI user keeps no filter of that view). The statements are in a file of /tmp (tmpfs), with the values as they were, never by hand.
kept_filter_file=""
save_kept_filter() {
	kept_filter_file=$(mktemp /tmp/topo_t_kept_filter.XXXXXX)
	if ! mysql -N -u"$user" zabbix -e "SELECT CONCAT('INSERT INTO profiles (profileid, userid, idx, idx2, value_id, value_int, value_str, source, type) VALUES (', profileid, ', ', userid, ', ', QUOTE(idx), ', ', idx2, ', ', value_id, ', ', value_int, ', ', QUOTE(value_str), ', ', QUOTE(source), ', ', type, ');') FROM profiles WHERE userid = (SELECT userid FROM users WHERE username = 'Admin') AND idx LIKE 'web.topology.filter.%'" > "$kept_filter_file" 2>/dev/null; then
		rm -f "$kept_filter_file"; kept_filter_file=""
	fi
}
restore_kept_filter() {
	[ -n "$kept_filter_file" ] || return 0
	local admin
	admin=$(mysql -N -u"$user" zabbix -e "SELECT userid FROM users WHERE username = 'Admin'" 2>/dev/null)
	if [ -n "$admin" ]; then
		mysql -u"$user" zabbix -e "DELETE FROM profiles WHERE userid = $admin AND (idx LIKE 'web.topology.filter.%' OR idx LIKE 'web.topology.snapshots.%')" 2>/dev/null
		[ -s "$kept_filter_file" ] && mysql -u"$user" zabbix < "$kept_filter_file" 2>/dev/null
	fi
	rm -f "$kept_filter_file"; kept_filter_file=""
}
# task 233 (D134): the harness changes the data of the stand; with the automatic runs on (server/033: the settle time asks for a run after a change of data) a run in the middle of it changes the stored
# topology and the last run, and a check that reads them (superseded_context_check, unresolved_check) fails by the order of the tests. The automatic runs are stopped for the harness and put back as they were.
auto_stopped_saved=$(mysql -N -u"$user" zabbix -e "SELECT automatic_runs_stopped FROM topo_run WHERE id = 1" 2>/dev/null)
restore_automatic_runs() {
	[ -z "$auto_stopped_saved" ] || mysql -u"$user" zabbix -e "UPDATE topo_run SET automatic_runs_stopped = $auto_stopped_saved WHERE id = 1" 2>/dev/null
}
[ -z "$auto_stopped_saved" ] || mysql -u"$user" zabbix -e "UPDATE topo_run SET automatic_runs_stopped = 1 WHERE id = 1" 2>/dev/null
# one trap: a second `trap ... EXIT` replaces the first (the legend and the results file were not cleaned before task 161)
trap 'restore_kept_filter; restore_legend; clean_ui_user_rows; restore_automatic_runs; lab_lock_release; rm -f "$results"' EXIT

save_kept_filter      # before the first test: a test of any area may change the rows

fresh() {
	mysql -u"$user" -e "DROP DATABASE IF EXISTS $1; CREATE DATABASE $1" || exit 2
}

# the number of checks a log shows: the larger of the lines "ok: ..." and the total the test prints ("OK: N checks", "N of N checks passed", "Ran N tests", "OK (N tests, ...)"; a test that prints both would count twice if they were added)
count_of() {
	awk '
		/^[ \t]*(ok|PASS)[: ]/ { lines++ }
		/^OK: [0-9]+ checks/ { total += $2 }
		/^check [a-z]+: ok/ { lines++ }
		/^[0-9]+ of [0-9]+ checks passed/ { total += $1 }
		/^Ran [0-9]+ tests? / { total += $2 }
		/^OK \([0-9]+ tests?,/ { gsub(/\(/, "", $2); total += $2 }
		/^run time: .* \([0-9]+ cases\)/ { match($0, /\([0-9]+ cases\)/); total += substr($0, RSTART + 1, RLENGTH - 8) }
		END { print (total > lines ? total : lines) + 0 }' "$1"
}

# task 160 part 6: the rows of the kept graph filter of Admin are watched: a test that changes their number is named in the output ("NOTE: ... changed the kept filter rows of Admin"), so the statement
# that removes them is found by the run itself. The count is read after each test; the first reading is the start of the run.
kept_rows_count() {
	mysql -N -u"$user" zabbix -e "SELECT COUNT(*) FROM profiles WHERE userid = (SELECT userid FROM users WHERE username = 'Admin') AND idx LIKE 'web.topology.filter.%'" 2>/dev/null
}
kept_rows_last=$(kept_rows_count)
kept_rows_start=$kept_rows_last

record() {   # record <name> <PASS|FAIL|SKIP> <seconds> <log or reason>
	local name=$1 status=$2 secs=$3 info=$4 count=0 kept_now
	kept_now=$(kept_rows_count)
	if [ "$kept_now" != "$kept_rows_last" ]; then
		echo "NOTE: $name changed the kept filter rows of Admin ($kept_rows_last -> $kept_now)"
		kept_rows_last=$kept_now
	fi
	if [ "$status" != SKIP ]; then count=$(count_of "$info"); info=$info; fi
	printf '%s|%s|%s|%s|%s\n' "$name" "$status" "$count" "$secs" "$info" >>"$results"
	case $status in
		PASS) echo "pass  $name" ;;
		SKIP) echo "SKIP  $name   ($info)" ;;
		INFRA) echo "INFRA $name   ($info)"; failed=1 ;;
		*) echo "FAIL  $name   ($info)"; failed=1 ;;
	esac
}

# exec <name> <log> <command...>: runs the command, logs its output, records the verdict
exec_test() {
	local name=$1 log=$2 s rc
	shift 2
	selected "$name" || return 0
	s=$(date +%s)
	"$@" >"$log" 2>&1
	rc=$?
	record "$name" $([ $rc = 0 ] && echo PASS || echo FAIL) $(( $(date +%s) - s )) "$log"
}

# page_test <name> <log> <command...> (task 098 §2): a check of the real page. Each run has a limit of PAGE_TIMEOUT seconds (default 900). An infrastructure error is the limit, "chrome did not start",
# "login failed", or no result line at all (a Chrome that did not answer): it is retried once, and counted apart ("infrastructure: <n>"); a check that FAILS (a result line says so) is never retried.
infra=0
page_infra() {   # page_infra <rc> <log>: 0 when the run was an infrastructure error
	local rc=$1 log=$2
	[ "$rc" = 0 ] && return 1
	[ "$rc" = 124 ] && return 0
	grep -qE 'chrome did not start|login failed' "$log" && return 0
	grep -qE '^(check [a-z]+: (ok|FAILED)|[ \t]*(ok|FAIL):|[0-9]+ check\(s\) FAILED|All .* passed)' "$log" && return 1
	return 0
}
page_test() {
	local name=$1 log=$2 s rc attempt
	shift 2
	selected "$name" || return 0
	s=$(date +%s)
	for attempt in 1 2; do
		timeout "${PAGE_TIMEOUT:-900}" "$@" >"$log" 2>&1
		rc=$?
		page_infra $rc "$log" || break
		infra=$(( infra + 1 ))
		echo "infra $name   (attempt $attempt, exit $rc; see $log)"
		[ $attempt = 1 ] && cp "$log" "$log.attempt1"
	done
	restore_legend   # a check may open or close the legend (it is kept for the user): the next one finds it as it was, an open legend covers nodes and lines from the real mouse (task 221)
	if page_infra $rc "$log"; then
		record "$name" INFRA $(( $(date +%s) - s )) "$log"
	else
		record "$name" $([ $rc = 0 ] && echo PASS || echo FAIL) $(( $(date +%s) - s )) "$log"
	fi
}

php_test() {   # php_test <database> <test> [dsn|name]
	local db=$1 test=$2 style=${3:-dsn} arg
	if [ "$style" = dsn ]; then
		arg="mysql:host=localhost;dbname=$db;charset=utf8mb4"
	else
		arg=$db
	fi
	exec_test "$test" "/tmp/topo_t_$(basename "$test" .php).log" php "$here/$test" "$arg" "$user" "$password"
}

skip() {   # skip <name> <reason>
	record "$1" SKIP 0 "$2"
}

# ---- 1. PHP tests with a database of their own ----
for t in discovery/test_topology_model.php discovery/test_junction.php \
		test_contradiction_rule.php test_lazy_host_nodes.php discovery/test_json_conditions.php discovery/test_run_reasons.php \
		discovery/test_addresses.php discovery/test_decision_keys.php; do
	selected "$t" || continue
	db=topo_t_$(basename "$t" .php | cut -c6-40)
	fresh "$db"
	php_test "$db" "$t"
	[ $failed = 0 ] && mysql -u"$user" -e "DROP DATABASE $db"
done

# ---- 2. PHP tests without a database ----
for t in test_find_device.php test_speed_mismatch.php test_freshness.php test_agent_interface_keys.php test_node_label.php test_hop_scope.php test_leaf_groups.php test_device_class.php test_junction_segment.php; do
	exec_test "$t" "/tmp/topo_t_$(basename "$t" .php).log" php "$here/$t"
done

exec_test "discovery/test_zabbix_links.php" /tmp/topo_t_zabbix_links.log php "$here/discovery/test_zabbix_links.php"      # task 149 part 5: every link of the topology page names a page that this tree has (the source, no database)
exec_test "discovery/test_topology_type_form.php" /tmp/topo_t_type_form.log php "$here/discovery/test_topology_type_form.php"      # task 138: release 1 offers four topology types and four step sources (the form code in PHP, no browser, no database)
exec_test "discovery/test_contract_tables.php" /tmp/topo_t_contract_tables.log php "$here/discovery/test_contract_tables.php"      # task 141: the two copies of the row contract (lld_topology.c, CTopologySection.php) say the same, and the comparison fails for each kind of difference (no server, no database, no login)
exec_test "discovery/test_template_built.php" /tmp/topo_t_template_built.log php "$here/discovery/test_template_built.php"      # the committed "Topology by SNMP" is what build_template.php writes
exec_test "discovery/test_host_name.php" /tmp/topo_t_host_name.log php "$here/discovery/test_host_name.php"      # task 175: the host name of Create host from the system name, page and create_hosts.py (no server, no database, no login)
exec_test "discovery/test_json_compare.php" /tmp/topo_t_json_compare.log php "$here/discovery/test_json_compare.php"      # task 182: json_same(), JSON from a column compared without the order of its keys (MySQL 8.4)

# ---- 3. Python and JS tests that need nothing of the lab ----
# the pure parts of the graph (ui/js/topology.graph.js: labels, sizes, collision, radial placement, parallel links, the run line), task 090
if command -v node >/dev/null; then
	exec_test "test_topology_graph.js" /tmp/topo_t_topology_graph.log node "$here/test_topology_graph.js"
else
	skip "test_topology_graph.js" "node is not installed"
fi
# task 242 part 10: the heading above the panel keeps no text of the panel before it
if command -v node >/dev/null; then
	exec_test "test_panel_title.js" /tmp/topo_t_panel_title.log node "$here/test_panel_title.js"
else
	skip "test_panel_title.js" "node is not installed"
fi
exec_test discovery/test_push.py /tmp/topo_t_test_push.log python3 "$here/discovery/test_push.py"
# the C unit tests of the topology (task 241): the only run of normalization_cases.json; a build tree of its own (~/work/unittestbuild, a few minutes the first time)
if [ -e /usr/include/cmocka.h ] && [ -e /usr/include/yaml.h ]; then
	exec_test lab/c_unit_check.py /tmp/topo_t_c_unit.log "$labpy" "$here/lab/c_unit_check.py"
else
	skip lab/c_unit_check.py "needs the headers of cmocka and libyaml (libcmocka-dev, libyaml-dev)"
fi

# the native step of the walk: the standalone driver, linked against the built tree
if (cd "$here/discovery/step_golden" && ./build.sh >/tmp/topo_t_step_build.log 2>&1); then
	exec_test discovery/step_golden/compare.php /tmp/topo_t_step_compare.log php "$here/discovery/step_golden/compare.php"
	exec_test discovery/step_golden/edge_cases.php /tmp/topo_t_step_edge.log php "$here/discovery/step_golden/edge_cases.php"
	# the YAML cases of the step (tests/libs/zbxpreproc/zbx_item_preproc.yaml) through the driver: no cmocka needed (handoff 071)
	if [ -x "$labpy" ]; then
		exec_test discovery/step_golden/check_yaml_cases.py /tmp/topo_t_step_yaml.log "$labpy" "$here/discovery/step_golden/check_yaml_cases.py"
		exec_test discovery/step_golden/multi_source.py /tmp/topo_t_step_multi.log "$labpy" "$here/discovery/step_golden/multi_source.py"      # task 223 part 2: the step with a list of sources on three corpus walks
	else
		skip discovery/step_golden/check_yaml_cases.py "no python with PyYAML at $labpy (LABPY)"
		skip discovery/step_golden/multi_source.py "no python at $labpy (LABPY)"
	fi
	# the step's LLD object in the Test dialog: CTopologySection::parseValue() and checkRows() (task 174 part 4; LLD spec 2.25 §2.7; no server, no database, no login)
	exec_test discovery/test_dialog_value.php /tmp/topo_t_dialog_value.log php "$here/discovery/test_dialog_value.php"
else
	skip discovery/step_golden/compare.php "build.sh failed (make the server first): /tmp/topo_t_step_build.log"
	skip discovery/step_golden/edge_cases.php "build.sh failed (make the server first): /tmp/topo_t_step_build.log"
	skip discovery/test_dialog_value.php "build.sh failed (make the server first): /tmp/topo_t_step_build.log"
fi

# ---- 4. lab unit tests and the converter of the corpus (PyYAML, mysql-connector: the lab venv) ----
if [ -x "$labpy" ]; then
	exec_test "lab/tests (unittest discover)" /tmp/topo_t_lab_unit.log bash -c "cd '$here/lab' && '$labpy' -m unittest discover -s tests"
	exec_test corpus/test_corpus_walk.py /tmp/topo_t_corpus_walk.log bash -c "cd '$here/corpus' && '$labpy' -m unittest test_corpus_walk.py"
	# task 240_fix part 4: the lab tests written as plain `def test_*` functions (pytest style: fixtures, pytest.skip) are not collected by unittest; they run through pytest, with the reason of every skip
	# printed (-rs) so that a skip is never a silent pass. Four of them read or write the database `zabbix` (their own rows, removed by their ids) and skip when the tree, the database or R1 is missing.
	if "$labpy" -c "import pytest" 2>/dev/null; then
		exec_test "lab/tests (pytest: the plain test functions)" /tmp/topo_t_lab_pytest.log bash -c "cd '$here/lab' && '$labpy' -m pytest -q -rs tests/test_bridge_path.py tests/test_port_follows_name.py tests/test_mgmt_ip_scope.py tests/test_same_address.py tests/test_topology_targets.py tests/test_topology_targets_db.py tests/test_topology_housekeeper_db.py tests/test_lld_settle.py tests/test_discovery_no_host.py tests/test_port_class.py tests/test_linklocal.py tests/test_topology_config.py tests/test_reset_topo.py"
	else
		skip "lab/tests (pytest: the plain test functions)" "no pytest in $labpy (LABPY): pip install pytest"
	fi
else
	skip "lab/tests (unittest discover)" "no python with PyYAML at $labpy (LABPY)"
	skip corpus/test_corpus_walk.py "no python with PyYAML at $labpy (LABPY)"
fi

# ---- 4a. the state of R1 at the start (task 110 section 4): a manual Device or a manual link that no check made (somebody made it by hand on the stand) is not a failure of a check. The run is
# reported as `infrastructure` with the ids, the checks that read the stand are not run, and nothing is deleted: the stand is restored from `--reset` by whoever runs it next.
# json-ok: strings compared as strings (the unquoted text on both sides), in a shell command
r1_dirty=$(mysql -N -u"$user" zabbix -e "SELECT CONCAT('manual Device ', id, ' ', IFNULL(JSON_UNQUOTE(JSON_EXTRACT(attrs, '\$.sysname')), '')) FROM topo_nodes WHERE type = 'device' AND JSON_UNQUOTE(JSON_EXTRACT(attrs, '\$.source')) = 'manual' UNION ALL SELECT CONCAT('manual link ', id) FROM topo_edges WHERE JSON_UNQUOTE(JSON_EXTRACT(attrs, '\$.discovered_via')) = 'manual' ORDER BY 1" 2>/dev/null)
if [ -n "$r1_dirty" ]; then
	printf 'R1 has manual data at the start of the run that no check made (not deleted; restore R1 from --reset):\n%s\n' "$r1_dirty" >/tmp/topo_t_r1_dirty.log
	record "R1 at the start: manual Device or link that no check made" INFRA 0 /tmp/topo_t_r1_dirty.log
	infra=$(( infra + 1 ))
fi

# ---- 5. checks on the state of the lab (the `zabbix` database, read only) ----
if [ -z "$r1_dirty" ]; then
s=$(date +%s)
php "$here/lab/php/view_scope_check.php" >/tmp/topo_t_view_scope.log 2>&1
rc=$?
if [ $rc = 2 ]; then
	skip lab/php/view_scope_check.php "the office stand hosts are not provisioned in the lab (labsim provision R1)"
else
	record lab/php/view_scope_check.php $([ $rc = 0 ] && echo PASS || echo FAIL) $(( $(date +%s) - s )) /tmp/topo_t_view_scope.log
fi
else
	skip lab/php/view_scope_check.php "R1 has manual data that no check made (INFRA above)"
fi

# task 226: the bind to interface of a pseudo port (a rolled-back transaction; needs a host with two interfaces)
s=$(date +%s)
php "$here/lab/php/pseudo_bind_check.php" >/tmp/topo_t_pseudo_bind.log 2>&1
rc=$?
if [ $rc = 2 ]; then
	skip lab/php/pseudo_bind_check.php "no host with two interfaces that have an index and no Device"
else
	record lab/php/pseudo_bind_check.php $([ $rc = 0 ] && echo PASS || echo FAIL) $(( $(date +%s) - s )) /tmp/topo_t_pseudo_bind.log
fi

# task 232 (D131 item 4, D133 item 4): topologyport.update (Bind to interface, name, description) and topologydevice.allowhost by token, as each kind of user; own data, removed at the end
if [ -n "${ZBX_TOKEN:-}" ]; then
	exec_test "lab/api_stage4e_check.py (API topologyport.update: Bind to interface, rights, audit, the page's result; topologydevice.allowhost)" /tmp/topo_t_api_stage4e.log python3 "$here/lab/api_stage4e_check.py"
else
	skip lab/api_stage4e_check.py "ZBX_TOKEN is not set"
fi

# task 234 (D17, D134 item 11): topologyport.create and .delete, topologylink.create, .update, .delete, .acceptdiscovery, .keep, .revoke by token, as each kind of user (about 90 s: the run lock rows wait 5 s each)
if [ -n "${ZBX_TOKEN:-}" ]; then
	exec_test "lab/api_stage4f_check.py (API topologyport.create/delete and topologylink.*: rights of both ends, refusals, audit, run lock, the page's result)" /tmp/topo_t_api_stage4f.log python3 "$here/lab/api_stage4f_check.py"
else
	skip lab/api_stage4f_check.py "ZBX_TOKEN is not set"
fi

# FR-C O-20 (D161): topologydevice.convertjunction by token and through the page's controller: all or nothing, the rights, Keep manual for the whole segment, audit, the next run (about 2 min; it needs a Junction on the stand;
# own data, removed at the end; it asks for two runs)
if [ -n "${ZBX_TOKEN:-}" ]; then
	exec_test "lab/junction_convert_check.py (API topologydevice.convertjunction: all or nothing, rights, Keep manual for the segment, audit, the next run, the controller)" /tmp/topo_t_junction_convert.log python3 "$here/lab/junction_convert_check.py"
else
	skip lab/junction_convert_check.py "ZBX_TOKEN is not set"
fi

# task 242 part 2 (D157 item 9): the C run takes the two settings of Administration -> General -> Topology and reads no macro (about 1 min; three runs of R1, the settings are put back)
if [ -n "${ZBX_TOKEN:-}" ]; then
	exec_test "lab/settings_check.py (the settings of Administration, General, Topology: the next run takes them, the macros change nothing)" /tmp/topo_t_settings.log "$labpy" "$here/lab/settings_check.py"
else
	skip lab/settings_check.py "ZBX_TOKEN is not set"
fi

# task 242 part 4 (D164): the C run writes the audit record "Topology run" of the runs that D164 names (about 2 min; runs of R1 with a deleted Device and a database trigger of the check, R1 is put back)
if [ -n "${ZBX_TOKEN:-}" ]; then
	exec_test "lab/run_audit_check.py (the audit record of a run: a user's run, a change, a failed reporter; none without a change or with the audit log off)" /tmp/topo_t_run_audit.log "$labpy" "$here/lab/run_audit_check.py"
else
	skip lab/run_audit_check.py "ZBX_TOKEN is not set"
fi

# ---- 5a. the expected results of the C run (task 215, D109): the stored topology of R1 now (the end of `labsim run R1 --reset`, step 4) against lab/expected/R1/step4.json; a difference is printed by natural key.
# The other scenarios stand up their own stands and leave R1 down: EXPECTED_STANDS=1 adds R1 (steps 0 to 4), D1 (0 to 10) and B1 (300 reporters, steps 0 to 2); restore R1 after it (`labsim run R1 --reset`). The
# vendor corpus is `lab/expected_check.py corpus --run` (about 50 minutes; replaces the C1 baseline compare of C1-core / full C1 for the topology of every walk).
if [ -z "$r1_dirty" ] && [ -x "$labpy" ]; then
	exec_test "lab/expected_check.py R1 (stored topology against the expected, step 4)" /tmp/topo_t_expected_r1.log "$labpy" "$here/lab/expected_check.py" R1
else
	skip "lab/expected_check.py R1" "R1 has manual data that no check made (INFRA above), or no lab python at $labpy"
fi
if [ "${EXPECTED_STANDS:-}" = 1 ]; then
	if [ -n "${ZBX_TOKEN:-}" ] && [ -x "$labpy" ]; then
		for sc in R1 D1 B1; do
			exec_test "lab/expected_check.py $sc --run (every step)" "/tmp/topo_t_expected_$sc.log" "$labpy" "$here/lab/expected_check.py" $sc --run
		done
	else
		skip "lab/expected_check.py R1, D1, B1 --run" "needs ZBX_TOKEN in the environment and the lab python"
	fi
fi

# task 150: the view script on the real answers of R1 (the superseded links of the selected SW15), in headless Chrome, no login (the harness of ui_check_037)
if [ -z "$r1_dirty" ] && command -v google-chrome >/dev/null; then
	s=$(date +%s)
	python3 "$here/ui_check_150/offline_context_check.py" SW15 >/tmp/topo_t_offline_context.log 2>&1
	rc=$?
	if grep -q 'no result from the page\|Trying to access array offset on false' /tmp/topo_t_offline_context.log; then
		skip ui_check_150/offline_context_check.py "the office stand hosts are not provisioned in the lab, or the page did not run"
	else
		record ui_check_150/offline_context_check.py $([ $rc = 0 ] && echo PASS || echo FAIL) $(( $(date +%s) - s )) /tmp/topo_t_offline_context.log
	fi
else
	skip ui_check_150/offline_context_check.py "no google-chrome, or R1 has manual data that no check made"
fi

# ---- 6. API tests of the frontend against the lab Zabbix (they create and remove their own hosts) ----
if [ -f "$phpunit" ] && [ -f "$repo/ui/tests/bootstrap.php" ]; then
	for t in testDiscoveryRuleTopologyStep testTopologyBySnmpTemplate testSettings; do
		exec_test "ui/tests/api_json/$t.php" "/tmp/topo_t_$t.log" bash -c "cd '$repo/ui/tests' && php -d include_path='.:$repo/ui' '$phpunit' --configuration phpunit.xml api_json/$t.php"
	done
else
	for t in testDiscoveryRuleTopologyStep testTopologyBySnmpTemplate testSettings; do
		skip "ui/tests/api_json/$t.php" "no phpunit 8.5 phar at $phpunit (PHPUNIT) or no ui/tests/bootstrap.php"
	done
fi

# ---- 6a. the server: a DEVICE rule with more than one valid row gives an empty snapshot and the info text (LLD spec 2.19 section 3.5; makes and deletes one host) ----
if [ -n "${ZBX_TOKEN:-}" ] && [ -x "$repo/bin/zabbix_sender" ]; then
	exec_test discovery/device_rows_check.py /tmp/topo_t_device_rows.log python3 "$here/discovery/device_rows_check.py"
else
	skip discovery/device_rows_check.py "needs ZBX_TOKEN in the environment and bin/zabbix_sender"
fi

# ---- 6b. the server: the snapshot clock (C-136 to C-140, task 128 part 2; makes and deletes one host; a few minutes of waiting for the server) ----
if [ -n "${ZBX_TOKEN:-}" ] && [ -x "$repo/bin/zabbix_sender" ]; then
	exec_test discovery/test_snapshot_clock.py /tmp/topo_t_snapshot_clock.log python3 "$here/discovery/test_snapshot_clock.py"
else
	skip discovery/test_snapshot_clock.py "needs ZBX_TOKEN in the environment and bin/zabbix_sender"
fi

# ---- 6c. the server: the result of the collection in the snapshot (D56, C-300, task 174 part 3; makes and deletes one host; puts the run request back) ----
if [ -n "${ZBX_TOKEN:-}" ] && [ -x "$repo/bin/zabbix_sender" ]; then
	exec_test discovery/test_snapshot_result.py /tmp/topo_t_snapshot_result.log python3 "$here/discovery/test_snapshot_result.py"
else
	skip discovery/test_snapshot_result.py "needs ZBX_TOKEN in the environment and bin/zabbix_sender"
fi

# ---- 6d. the ids of the topology rows: a run, a manual Device with 200 ports, a run (task 241, D165 item 4; makes and deletes one host and three Devices) ----
if [ -n "${ZBX_TOKEN:-}" ] && [ -x "$repo/bin/zabbix_sender" ]; then
	exec_test lab/id_collision_check.py /tmp/topo_t_id_collision.log python3 "$here/lab/id_collision_check.py"
else
	skip lab/id_collision_check.py "needs ZBX_TOKEN in the environment and bin/zabbix_sender"
fi

# ---- 6e. nothing outside database/topology needs a file of it (task 241 parts 3 and 6): a search, a build of the tree without the directory, a page served by a copy of ui/ alone ----
exec_test "lab/standalone_check.py references" /tmp/topo_t_standalone_references.log python3 "$here/lab/standalone_check.py" references
exec_test "lab/standalone_check.py build" /tmp/topo_t_standalone_build.log python3 "$here/lab/standalone_check.py" build
if [ -n "${ZBX_UI_USER:-}" ] && [ -n "${ZBX_UI_PASSWORD:-}" ]; then
	exec_test "lab/standalone_check.py page" /tmp/topo_t_standalone_page.log python3 "$here/lab/standalone_check.py" page
else
	skip "lab/standalone_check.py page" "needs ZBX_UI_USER and ZBX_UI_PASSWORD in the environment"
fi
# the C copies of the normalization tables of the spec (make check of tests/ ran this until task 241)
exec_test "discovery/gen_port_name_forms.py --check" /tmp/topo_t_port_name_forms.log python3 "$here/discovery/gen_port_name_forms.py" --check

# ---- 6d. the topology prototype on the running Zabbix: API, inheritance, export and import, the server's mapping, rights (task 210 part 6; in the harness by D117 item 6). Its template and hosts are its own
# (prefix tp210-, its own uuids: the lab template "Topology by SNMP" is not touched) and are deleted at the end ----
t=lab/prototype_api/test_topology_prototype_api.py
if [ -n "${ZBX_TOKEN:-}" ] && [ -x "$repo/bin/zabbix_sender" ] && [ -x "$labpy" ]; then
	exec_test "$t" /tmp/topo_t_prototype_api.log bash -c "cd '$here/lab' && '$labpy' -m unittest prototype_api.test_topology_prototype_api"
else
	skip "$t" "needs ZBX_TOKEN in the environment, bin/zabbix_sender and the lab python"
fi

# ---- 7. the real page: layout and escaping (headless Chrome, logged in; the login comes from the environment) ----
if [ -n "$r1_dirty" ]; then
	skip "page checks and lab/php checks of the real page" "R1 has manual data that no check made (INFRA above)"
else
	if [ -n "${ZBX_UI_USER:-}" ] && [ -n "${ZBX_UI_PASSWORD:-}" ] && command -v google-chrome >/dev/null && [ -n "$(mysql -N -u"$user" zabbix -e "select 1 from hosts where host like 'SW12-%' limit 1" 2>/dev/null)" ]; then
		shot="$here/ui_check_040/page_shot.py"
		sw12=SW12-10-CORE-6000-48G
		page_test "page layout 1280x800, menu collapsed" /tmp/topo_t_page_1280.log python3 "$shot" --host $sw12 --depth 1 --select $sw12 --width 1280 --height 800 --menu collapsed --check layout --out /tmp/topo_t_page_1280.png
		page_test "page layout 1460x900, menu open" /tmp/topo_t_page_1460.log python3 "$shot" --host $sw12 --depth 1 --select $sw12 --width 1460 --height 900 --menu open --check layout --out /tmp/topo_t_page_1460.png
		# task 090 (model §12.1, §12.2): no node box overlaps another, at both window sizes, without a focus host (force placement) and with one (radial placement); the switch
		# "Show devices without links"; the Addresses of SW12 with the count and the folded sources
		page_test "page overlap 1500x900, nothing selected" /tmp/topo_t_overlap_1500.log python3 "$shot" --depth 1 --width 1500 --height 900 --menu open --check overlap --out /tmp/topo_t_overlap_1500.png
		page_test "page overlap 1280x800, nothing selected, menu collapsed" /tmp/topo_t_overlap_1280.log python3 "$shot" --depth 1 --width 1280 --height 800 --menu collapsed --check overlap --out /tmp/topo_t_overlap_1280.png
		page_test "page overlap 1500x900, focus SW12, depth 2 (radial)" /tmp/topo_t_overlap_radial_1500.log python3 "$shot" --host $sw12 --depth 2 --width 1500 --height 900 --menu open --check overlap --out /tmp/topo_t_overlap_radial_1500.png
		page_test "page overlap 1280x800, focus SW12, depth 2 (radial)" /tmp/topo_t_overlap_radial_1280.log python3 "$shot" --host $sw12 --depth 2 --width 1280 --height 800 --menu collapsed --check overlap --out /tmp/topo_t_overlap_radial_1280.png
		# the subject of the switch is a Device with no link at all: since the Junction projection (104) draws the three MikroTik Devices of SW18 port 6, the check makes one of its own for the
		# time of the check (a Device row with a name that no scenario uses; the next reset clears it too)
		mysql -uzabbix zabbix -e "INSERT IGNORE INTO ids (table_name, field_name, nextid) SELECT 'topo_nodes', 'id', COALESCE(MAX(id), 0) FROM topo_nodes;
			UPDATE ids SET nextid = LAST_INSERT_ID(nextid + 1) WHERE table_name = 'topo_nodes' AND field_name = 'id';
			INSERT INTO topo_nodes (id, type, attrs, created_at, updated_at) VALUES (LAST_INSERT_ID(), 'device', '{\"sysname\":\"ZZ-NO-LINK-CHECK\",\"chassis_id\":\"ZZ-NO-LINK-CHECK\"}', 0, 0)" 2>/dev/null
		page_test "page switch Show devices without links" /tmp/topo_t_unlinked.log python3 "$shot" --depth 1 --width 1500 --height 900 --menu open --check unlinked --out /tmp/topo_t_unlinked.png
		# json-ok: a fixture cleanup / probe by a marker text of the check itself, not a comparison of a typed value
		mysql -uzabbix zabbix -e "DELETE FROM topo_nodes WHERE type='device' AND attrs LIKE '%ZZ-NO-LINK-CHECK%'" 2>/dev/null
		# a Host without a Device and without a link (a throwaway host through the API): not drawn, drawn with the switch, drawn as the focus host (091)
		if [ -n "${ZBX_TOKEN:-}" ]; then
			page_test "page: a Host without a Device and without a link" /tmp/topo_t_nolink_host.log python3 "$here/ui_check_040/nolink_host.py"
		else
			skip "page: a Host without a Device and without a link" "needs ZBX_TOKEN in the environment"
		fi
		# a real mouse double click on the SW18 parent and on an unfolded leaf folds the group, the panel shows it, no zoom (091)
		# task 175 part 7: the bundle parts (release 3, D6) are skipped by default in the check itself (TOPOLOGY_BUNDLE=1 turns them on)
		page_test "page: real double click folds a group" /tmp/topo_t_dblclick.log python3 "$here/ui_check_040/dblclick_check.py"
		page_test "page: selection after Apply (focus host selected; without a focus host nothing, no panel; first load nothing)" /tmp/topo_t_selection.log python3 "$here/ui_check_040/selection_check.py"
		page_test "page: one header for the graph and the last run view (2.98: title, switch, Back, Neighbor reports, warning box, kiosk, width)" /tmp/topo_t_header.log python3 "$here/ui_check_040/header_check.py"
		page_test "page: the filter is the standard collapsible filter (button Filter level with the switch, two columns, kept open/closed, Apply and Reset keep the same keys)" /tmp/topo_t_filter_collapse.log python3 "$here/ui_check_040/filter_collapse_check.py"
		page_test "page: the graph area states and Find a device (empty start, skeleton, groups and kinds, Outside the filter; task 188 part 3)" /tmp/topo_t_graph_area.log python3 "$here/ui_check_040/graph_area_check.py"
		# task 175 part 7: the bundle parts (release 3, D6) are skipped by default in the check itself (TOPOLOGY_BUNDLE=1 turns them on)
		page_test "page: the menu of a node name (host menu and section Topology; Device without host; neighbor name in Links)" /tmp/topo_t_menu.log python3 "$here/ui_check_040/menu_check.py"
		# the pointer 5 px beside a line hovers it; the nearest of parallel lines (the pairs of SW12, a bundle and a manual link) (092)
		# task 175 part 7: the bundle parts (release 3, D6) are skipped by default in the check itself (TOPOLOGY_BUNDLE=1 turns them on)
		page_test "page: hit area of a line (real mouse events)" /tmp/topo_t_hit.log python3 "$here/ui_check_040/hit_check.py"
		# task 175 part 7: the bundle parts (release 3, D6) are skipped by default in the check itself (TOPOLOGY_BUNDLE=1 turns them on)
		page_test "page: node panel structure, row and line hover, host menu, Focus, Unlink confirmation (real mouse events)" /tmp/topo_t_panel.log python3 "$here/ui_check_040/panel_check.py"
		page_test "page: link panel and the menu of a line (header, problems on the ports, Link details, Delete link; task 189 part 2)" /tmp/topo_t_link_panel.log python3 "$here/ui_check_040/link_panel_check.py"
		page_test "page: pair panel (candidates, Keep radio, Merge into, consequence; task 189 part 4)" /tmp/topo_t_decision.log python3 "$here/ui_check_040/decision_panel_check.py"
		page_test "page: the four confirmation dialogs (Delete link, a manual link, Delete Device, Remove association; task 189 part 3)" /tmp/topo_t_confirm.log python3 "$here/ui_check_040/confirm_check.py"
		# task 172, repaired and added in task 222 (needs ZBX_TOKEN too; own data, removed at the end; screenshots in /tmp)
		page_test "page: Create host and Associate on the topology page (C-288 to C-293)" /tmp/topo_t_create_host.log python3 "$here/ui_check_040/create_host_check.py" /tmp
		# task 197 level 2: the frontend export and import of a template with a stored rule of type 3 (needs ZBX_TOKEN too; own data, removed at the end)
		page_test "page: topology prototypes (tab, one button, the modal form, add, edit, delete; template and host; task 221)" /tmp/topo_t_topology_prototype.log python3 "$here/ui_check_040/topology_prototype_check.py"
		page_test "page: export and import of a template with a stored prototype of section 3 (Delete missing; task 197)" /tmp/topo_t_export_import.log python3 "$here/ui_check_040/export_import_check.py"
		# the Fold / Unfold toggle in the group and parent panels, Back in a panel opened from another panel (098)
		# task 175 part 7: the bundle parts (release 3, D6) are skipped by default in the check itself (TOPOLOGY_BUNDLE=1 turns them on)
		page_test "page: Fold / Unfold toggle and Back in the panel" /tmp/topo_t_stack.log python3 "$here/ui_check_040/stack_check.py"
		# task 238 part 1: a real click on Delete link of two Ports with an active and a superseded link: only the active link goes (API 0.43 §6.3, model §9.1 F-3)
		page_test "page: Delete link of two Ports with an active and a superseded link (only the active goes; task 238)" /tmp/topo_t_unlink_superseded.log python3 "$here/ui_check_040/unlink_superseded_check.py"
		# the Junction projection (§12.6, 104): one node on the anchor Port, lines to the Devices behind it, its read-only panel, Back, the selection ring
		page_test "page: Junction projection (node, lines, panel, Back)" /tmp/topo_t_junction_page.log python3 "$here/ui_check_040/junction_check.py"
		# Convert to device on a Junction (FR-C O-20, D161): the button, the form, the question about a name that exists, Convert, the new Device drawn and selected; the Device is removed after it
		page_test "page: Convert to device on a Junction (button, form, same-name question, Convert, the new Device; D161)" /tmp/topo_t_junction_convert_page.log python3 "$here/ui_check_040/junction_convert_page_check.py"
		# a manual Device: the create dialog, the panel, a manual port, a link, edit, delete (099; the database login of the harness, `mysql -uzabbix zabbix`)
		page_test "page: manual Device (create, port, link, edit, delete; real mouse and keyboard events)" /tmp/topo_t_manual_device.log python3 "$here/ui_check_040/manual_device_check.py"
		# Bind to interface (107): create, link, Promote to a lab host, Bind / Unbind with real mouse events, the load of the interface, the refusal, Depromote, Delete; nothing is left
		page_test "page: Bind to interface (dialog, bound port, load, refusal, Unbind)" /tmp/topo_t_bind_page.log python3 "$here/ui_check_040/bind_check.py"
		# Find a device (task 119 section 2, model 2.100 §12.1): name, MAC, IP, the limit, a hidden Device found and shown, the filter unchanged
		page_test "page: Find a device (name, MAC in all forms, IP, markup, the limit; a hidden Device drawn, selected, panned to; the filter does not change)" /tmp/topo_t_find.log python3 "$here/ui_check_040/find_check.py"
		# the mark "speed mismatch" and the port alias (task 119 sections 3 and 4, model 2.100 §12.3 and §12.5): tooltip, link panel, Links row, Ports section, escaping, the cut
		page_test "page: speed mismatch mark and port alias (tooltip, link panel, Links row, Ports section; escaped; the alias is cut, the port name is not)" /tmp/topo_t_speed_alias.log python3 "$here/ui_check_040/speed_alias_check.py"
		# the warning mark on the line of a speed mismatch (task 120, model 2.101 §12.3): visible with no hover, a click, the bundle, no overlap after the layout, an unfold and a drag, the legend row, the short mark of the Links row
		page_test "page: warning mark of a speed mismatch (line, bundle, click, overlap after layout, unfold and drag, legend, Links row)" /tmp/topo_t_speed_mark.log python3 "$here/ui_check_040/speed_mark_check.py"
		page_test "page: the badge of a contradicted link opens the line menu" /tmp/topo_t_badge.log python3 "$here/ui_check_040/badge_check.py"
		page_test "page: a real contradiction: badges, Keep manual, Accept discovery by real clicks (C-020, C-205)" /tmp/topo_t_contra.log python3 "$here/ui_check_040/contradiction_click_check.py"
		page_test "page: rows_chassis_invalid in Needs attention of the last run view (2.112)" /tmp/topo_t_chassis.log python3 "$here/ui_check_040/chassis_invalid_check.py"
		page_test "page: a Junction of old data is stale (2.128)" /tmp/topo_t_stale_junction.log python3 "$here/ui_check_040/stale_junction_check.py"
		page_test "page: a click on a group node unfolds it in 500 ms with no task over 200 ms, once (states after Reset)" /tmp/topo_t_unfold_time.log python3 "$here/ui_check_040/unfold_time_check.py"
		page_test "page: Last run, part Snapshots (the states fresh, old, not_used, none, the ignored value; the API and the page, own host)" /tmp/topo_t_snapshots.log python3 "$here/ui_check_040/snapshots_check.py"
		page_test "page: Snapshots, the reasons of an empty or partial snapshot (D56, C-298, C-299; own host and R1)" /tmp/topo_t_snapshots_reasons.log python3 "$here/ui_check_040/snapshots_reasons_check.py" --shots /tmp
		page_test "page: a failed run opens no dialog (D57 item 2; the page polls a run that fails, the page opened with the last run error)" /tmp/topo_t_failed_run.log python3 "$here/ui_check_040/failed_run_check.py" --shots /tmp
		# the row contract on the server and on the frontend side, the same table (task 128 part 1, model §5.2): trapper rules, zabbix_sender, snapshots.get and the info text; CTopologySection::checkRows
		page_test "page: row contract (28 cases through trapper rules and CTopologySection::checkRows, own host)" /tmp/topo_t_row_contract.log python3 "$here/ui_check_040/row_contract_check.py"
		page_test "page: Last run, observations local_port_unresolved (the row, its port reference and reason, the filter by the result)" /tmp/topo_t_unresolved.log python3 "$here/ui_check_040/unresolved_check.py"
		page_test "page: Bind to interface by name (a host of the agent template: no index, load, refusal, Unbind)" /tmp/topo_t_bind_name_page.log python3 "$here/ui_check_040/bind_check.py" --by-name
		# task 231 part 4 (D128, D131 item 3): the row menu of a pseudo port (Bind to interface / Unbind, no Rename or Delete), a reporter's pseudo port, the no_binding text of the link panel; own data
		page_test "page: Bind to interface of a pseudo port (row menu, a reporter's pseudo port, the text of no_binding)" /tmp/topo_t_pseudo_menu_page.log python3 "$here/ui_check_040/pseudo_bind_menu_check.py"
	# task 151: the checks of tasks 149 and 150 on the real page (the kept filter, a rule that is not supported, the link of a rule, the superseded links of a selected node)
	page_test "page: the kept filter (Reset, Apply, the menu, a link with another filter; the UI user keeps no filter)" /tmp/topo_t_kept_filter.log python3 "$here/ui_check_040/kept_filter_check.py"
	page_test "page: a rule that is not supported (Last run, Snapshots, the filter, the error escaped)" /tmp/topo_t_not_supported.log python3 "$here/ui_check_040/not_supported_check.py"
	page_test "page: the Snapshots view (three items of the switch, the list, the filters; nothing of it in Last run)" /tmp/topo_t_snapshots_view.log python3 "$here/ui_check_040/snapshots_view_check.py"
	page_test "page: the filter row of the Snapshots view (fields, Apply, kept filter, link, Reset, width 1460 and 1432; C-255 C-256 C-257 C-283)" /tmp/topo_t_snapshots_filter.log python3 "$here/ui_check_040/snapshots_filter_check.py"
	page_test "page: Topology observations of a host (columns and filter without the type; task 221)" /tmp/topo_t_topology_observation.log python3 "$here/ui_check_040/topology_observation_check.py"
	page_test "page: the discovery rule link of a Snapshots row opens the rule" /tmp/topo_t_rule_link.log python3 "$here/ui_check_040/rule_link_check.py"
	page_test "page: superseded links in the context of a selected node, Replaced links, the legend" /tmp/topo_t_superseded_context.log python3 "$here/ui_check_040/superseded_context_check.py"
	# the load of the side that has items, "no data" and the reason for the side that has none (110, FR-C V-12)
	page_test "page: a link to an end device: the load of one side, no data on the other (real mouse events)" /tmp/topo_t_nodata.log python3 "$here/ui_check_040/no_data_check.py"
		# the first layout is the same at every load: 10 loads at each size, positions equal within 1 px, the overlap check passes every time (101)
		page_test "page: deterministic first layout (10 + 10 loads)" /tmp/topo_t_determinism.log python3 "$here/ui_check_040/determinism_check.py"
		# the time budget of the node panel: SW12 is complete within 300 ms on the quiet VM, the goal 200 ms is printed (a note on a loaded one) (102, 105)
		page_test "page: the panel of SW12 is complete within 300 ms (median of 5 clicks; goal 200 ms)" /tmp/topo_t_panel_time.log python3 "$here/ui_check_040/panel_time_check.py"
		# Fit puts the whole graph in the window; the leaves of an unfolded group are on an arc (092)
		page_test "page: Fit 1500x900" /tmp/topo_t_fit_1500.log python3 "$shot" --depth 1 --width 1500 --height 900 --menu open --check fit --out /tmp/topo_t_fit_1500.png
		page_test "page: Fit 1280x800, menu collapsed" /tmp/topo_t_fit_1280.log python3 "$shot" --depth 1 --width 1280 --height 800 --menu collapsed --check fit --out /tmp/topo_t_fit_1280.png
		page_test "page: the leaves of SW18 on an arc" /tmp/topo_t_arc.log python3 "$shot" --depth 1 --width 1500 --height 900 --menu open --check arc --out /tmp/topo_t_arc.png
		page_test "page Addresses of SW12 (count, folded sources)" /tmp/topo_t_addr_sw12.log python3 "$shot" --host $sw12 --depth 1 --eval "(async () => { await view.selectNode(Array.from(view.nodes.values()).find(n => n.type === 'device' && n.label === '$sw12')); document.querySelectorAll('#topology-details details.topology-identity, #topology-details details.topology-addresses').forEach(d => { d.open = true; }); return 1; })()" --width 1500 --height 900 --menu open --check addresses --out /tmp/topo_t_addr_sw12.png
		page_test "page escaping (labels and cells)" /tmp/topo_t_page_escape.log python3 "$shot" --host $sw12 --depth 1 --select $sw12 --width 1460 --height 900 --check escape --out /tmp/topo_t_page_escape.png
		# the menu item, the last run view and its links, started_by of a run started from the page, the new filters of topology.observations.get, a user that is not a Super admin (076)
		exec_test "lab/php/lastrun_http_check.php" /tmp/topo_t_lastrun_http.log php "$here/lab/php/lastrun_http_check.php"
		page_test "page last run view 1500x1100, menu open" /tmp/topo_t_lastrun_1500.log python3 "$shot" --action "topology.view&view=lastrun" --width 1500 --height 1100 --menu open --check lastrun --out /tmp/topo_t_lastrun_1500.png
		page_test "page last run view 1280x1100, menu collapsed" /tmp/topo_t_lastrun_1280.log python3 "$shot" --action "topology.view&view=lastrun" --width 1280 --height 1100 --menu collapsed --check lastrun --out /tmp/topo_t_lastrun_1280.png
		# the section Addresses of a Device without association (051): the office stand's SW15 and its neighbor NA12502000654
		if [ -n "$(mysql -N -u"$user" zabbix -e "select 1 from hosts where host = 'SW15-10-POE-6000-24G' limit 1" 2>/dev/null)" ]; then
			page_test "page Addresses labels 1280x800, menu collapsed" /tmp/topo_t_addr_1280.log python3 "$shot" --host SW15-10-POE-6000-24G --depth 1 --select NA12502000654 --width 1280 --height 800 --menu collapsed --check addresses --out /tmp/topo_t_addr_1280.png
			page_test "page Addresses labels 1460x900, menu open" /tmp/topo_t_addr_1460.log python3 "$shot" --host SW15-10-POE-6000-24G --depth 1 --select NA12502000654 --width 1460 --height 900 --menu open --check addresses --out /tmp/topo_t_addr_1460.png
		else
			skip "page Addresses labels (ui_check_040/page_shot.py --check addresses)" "the office host SW15-10-POE-6000-24G is not in the lab"
		fi
		# the duplicate panel and the filter "possible duplicate" (057): the MikroTik Devices of SW18 share the address 192.168.88.1
		# json-ok: a fixture cleanup / probe by a marker text of the check itself, not a comparison of a typed value
		if [ -n "$(mysql -N -u"$user" zabbix -e "select 1 from topo_nodes where type = 'device' and attrs like '%same_address%' limit 1" 2>/dev/null)" ] && [ -n "$(mysql -N -u"$user" zabbix -e "select 1 from hosts where host = 'SW19-09-POE-6000-24G' limit 1" 2>/dev/null)" ]; then
			page_test "page duplicate panel and filter 1460x900, menu open" /tmp/topo_t_dup_1460.log python3 "$shot" --depth "" --select MikroTik --width 1460 --height 900 --menu open --check duplicates --out /tmp/topo_t_dup_1460.png
		else
			skip "page duplicate panel and filter (ui_check_040/page_shot.py --check duplicates)" "no Device with a same_address candidate in the lab (run the scenario R1 first) or the office host SW19 is missing"
		fi
	else
		skip "page layout and escaping (ui_check_040/page_shot.py)" "needs ZBX_UI_USER and ZBX_UI_PASSWORD in the environment, google-chrome, and the office stand host SW12 in the lab"
	fi
fi

# task 240_fix part 5: the API checks of stages 3 and 4 on R1 (own users, groups and Devices, removed at the end). api_stage4d_check.py runs last: it makes hosts for the Devices of R1 and runs the
# reconciliation, so restore R1 (--reset) after a run of the harness.
for c in 3 3b 4a 4c 4d; do
	if [ -n "${ZBX_TOKEN:-}" ]; then
		exec_test "lab/api_stage${c}_check.py" /tmp/topo_t_api_stage$c.log "${labpy}" "$here/lab/api_stage${c}_check.py"
	else
		skip "lab/api_stage${c}_check.py" "ZBX_TOKEN is not set"
	fi
done

# task 240_fix item 5: the fence of the C run (task 192, D101). It builds the server with the failpoint, runs c_fence_check.py and puts the normal binary back (about two builds and three restarts of
# the server), so it is asked for: FENCE_CHECK=1, which run_level3.sh sets.
if [ "${FENCE_CHECK:-}" = 1 ]; then
	if [ -n "${ZBX_TOKEN:-}" ]; then
		exec_test lab/c_fence_check.py /tmp/topo_t_c_fence.log "$here/lab/c_fence_run.sh"
	else
		skip lab/c_fence_check.py "ZBX_TOKEN is not set"
	fi
else
	skip lab/c_fence_check.py "FENCE_CHECK=1 is not set (level 3 sets it; it builds and restarts the server)"
fi

# ---- 8. the path through a Zabbix proxy and what the blind-spot badge reads (task 128 parts 3 and 4; model §6.7.0, §4.8). Not in a default run: it runs ingest on R1 after three reporters moved to the proxy, so R1 must be restored after it
#         (a new Device for every CDP-only neighbor of those reporters, in the segment of the proxy). Set LAB_PROXY=1; the proxy is made once with lab/setup/lab-proxy.sh create and started and stopped by the check ----
if [ "${LAB_PROXY:-}" = 1 ]; then
	if [ -n "${ZBX_TOKEN:-}" ] && [ -x "$here/../../src/zabbix_proxy/zabbix_proxy" ] && [ -x "$labpy" ]; then
		exec_test lab/proxy_check.py /tmp/topo_t_proxy_check.log "$labpy" "$here/lab/proxy_check.py"
		if [ -n "${ZBX_UI_USER:-}" ] && [ -n "${ZBX_UI_PASSWORD:-}" ] && command -v google-chrome >/dev/null; then
			page_test "page: the blind-spot badge with the proxy stopped, gone after the start (C-197)" /tmp/topo_t_blind_spot.log "$labpy" "$here/ui_check_040/blind_spot_check.py"
		else
			skip "page: the blind-spot badge with the proxy stopped" "needs ZBX_UI_USER, ZBX_UI_PASSWORD and google-chrome"
		fi
	else
		skip lab/proxy_check.py "needs ZBX_TOKEN, the built src/zabbix_proxy/zabbix_proxy and the lab python"
	fi
else
	skip lab/proxy_check.py "LAB_PROXY=1 is not set (it changes R1: restore R1 after it)"
fi

restore_kept_filter
clean_ui_user_rows
echo "kept filter rows of the UI user $ui_user: $(mysql -N -u"$user" zabbix -e "SELECT COUNT(*) FROM profiles WHERE userid = (SELECT userid FROM users WHERE username = '$ui_user') AND (idx LIKE 'web.topology.filter.%' OR idx LIKE 'web.topology.snapshots.%')" 2>/dev/null) at the end"
echo "kept filter rows of Admin: $(kept_rows_count) at the end, $kept_rows_start at the start of the run"

# ---- the table ----
echo
printf '%-62s %-5s %7s %7s\n' test result checks seconds
awk -F'|' '{ printf "%-62s %-5s %7s %7s\n", $1, $2, ($2 == "SKIP" ? "-" : $3), ($2 == "SKIP" ? "-" : $4) }' "$results"
awk -F'|' '$2 == "PASS" { p++; c += $3 } $2 == "FAIL" { f++ } $2 == "SKIP" { s++ } $2 == "INFRA" { i++ } END { printf "\n%d passed (%d checks), %d failed, %d skipped, infrastructure: %d; duration %d s\n", p, c, f, s, i, 0 }' "$results" | sed "s/duration 0 s/duration $(( $(date +%s) - start_all )) s/"
exit $failed
