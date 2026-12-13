#!/bin/bash
# build_server.sh — the build of ENVIRONMENT.md §4 for the lab, and a file `<binary>.commit` beside each binary it built (task 199 part 5; D104 item 8: `zabbix_server -V` has no commit).
#   build_server.sh                 ./bootstrap.sh when configure is missing, ./configure (the line of §4) when there is no Makefile, then make -j${BUILD_JOBS:-4}
#   build_server.sh --configure     run ./configure again (a changed configure line, a new library)
# The file `<binary>.commit` (text, key=value) says which tree the binary was made from:
#   commit=<git rev-parse HEAD>   tree_changed=no | yes   (yes: the tracked files below `changed:` differ from HEAD; untracked files do not count)   built_at=<date, ISO 8601>
# The binaries that it builds and marks: zabbix_server, zabbix_proxy, zabbix_agentd (src/<name>/<name>), zabbix_sender, zabbix_get (src/<name>/<name>). Two layouts:
#   - the tree where the binaries stay in `src/` (the server machine: `src/zabbix_server/zabbix_server`): the file is beside them there;
#   - the tree that also has installed copies (`sbin/zabbix_server`, `bin/zabbix_sender` ...; the dev machine): each copy that exists is replaced by the binary just built (install -m 755, nothing else of
#     `make install`) and gets its own file, so a copy never says a commit that it was not built from.
# No tracked file is changed (no edit of include/version.h). Needs a clean enough tree to be honest: a change of a tracked file is listed, not refused. Exit code: that of the build.
set -u
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../../../.." && pwd)
cd "$repo" || exit 2
configure_line='./configure --enable-proxy --enable-server --enable-agent --with-mysql --with-libcurl --with-net-snmp --with-libxml2 --prefix='"$repo"
if [ ! -f configure ]; then ./bootstrap.sh || exit $?; fi
if [ "${1:-}" = --configure ] || [ ! -f Makefile ]; then $configure_line || exit $?; fi
make -j"${BUILD_JOBS:-4}" || exit $?
commit=$(git rev-parse HEAD)
changed=$(git status --porcelain --untracked-files=no)
built_at=$(date -Iseconds)
mark() {      # mark <binary>: the file beside it
	{
		echo "commit=$commit"
		if [ -z "$changed" ]; then echo "tree_changed=no"; else echo "tree_changed=yes"; echo "changed:"; printf '%s\n' "$changed"; fi
		echo "built_at=$built_at"
	} > "$1.commit"
	echo "$1.commit: $commit, tree_changed=$([ -z "$changed" ] && echo no || echo yes)"
}
for name in zabbix_server zabbix_proxy zabbix_agentd zabbix_sender zabbix_get; do
	dir=$name; [ "$name" = zabbix_agentd ] && dir=zabbix_agent
	built=src/$dir/$name
	[ -x "$built" ] || continue
	mark "$built"
	for copy in "sbin/$name" "bin/$name"; do
		if [ -f "$copy" ]; then install -m 755 "$built" "$copy" && mark "$copy"; fi
	done
done
