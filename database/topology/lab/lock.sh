# Sourced by the scripts that change the lab (task 236 part 3): `lab_lock_take <note>` holds the lab for this script, `lab_lock_release` lets it go. A script that was started by another one of the same owner
# (run_level3.sh runs run_php_tests.sh) finds the lock held and leaves it to its caller. Needs $py (the lab python); $lab_dir is the directory of the lab (default: the current one).
lab_lock_took=0
lab_lock_take() {
	local out rc
	out=$(cd "${lab_dir:-.}" && "$py" -m labsim lock take --if-needed --note "$1" 2>&1); rc=$?
	case $rc in
		0) lab_lock_took=1 ;;
		10) lab_lock_took=0 ;;
		*) echo "$out" >&2; exit $rc ;;
	esac
}
lab_lock_release() {
	[ "$lab_lock_took" = 1 ] && (cd "${lab_dir:-.}" && "$py" -m labsim lock release >/dev/null 2>&1)
	lab_lock_took=0
}
