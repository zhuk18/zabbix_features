#!/usr/bin/env python3
"""Task 241: the C unit tests of the topology (`tests/zabbix_server/topology`), the only run of `normalization_cases.json`.

    c_unit_check.py            build the tests of the working tree and run every case of their yaml files

cmocka tests build only inside a source tree that was bootstrapped with `tests`, and the tree of the lab is not. So the check keeps a copy of the working tree in `~/work/unittestbuild`
(`UNITTEST_DIR`), configured once; each run copies the changed files to it and builds again (the first build takes a few minutes). Needs the headers of cmocka and libyaml.
The cases are given to the binary on stdin, one yaml document each, as `tests/tests_run.pl` does (its Perl modules are not needed).
No database, no server. Exit 0 when every case passed, 1 when one failed or the build failed, 2 when a header is missing.
"""
import filecmp
import glob
import os
import shutil
import subprocess
import sys

import yaml

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..'))
BUILD = os.environ.get('UNITTEST_DIR') or os.path.expanduser('~/work/unittestbuild')
TESTS = os.path.join('tests', 'zabbix_server', 'topology')
CONFIGURE = ['./configure', '--enable-server', '--with-mysql', '--with-libcurl', '--with-net-snmp', '--with-libxml2']


def sync():
    """Copy the files of the working tree that differ; a copied file gets a new time, so make sees it. Returns their number."""
    listed = subprocess.run(['git', 'ls-files', '-z', '--cached', '--others', '--exclude-standard'], cwd=REPO, capture_output=True, check=True).stdout
    changed = 0
    for name in filter(None, listed.decode().split('\0')):
        src, dst = os.path.join(REPO, name), os.path.join(BUILD, name)
        if os.path.islink(src) or not os.path.isfile(src):
            continue
        if os.path.isfile(dst) and filecmp.cmp(src, dst, shallow=False):
            continue
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.copyfile(src, dst)
        shutil.copymode(src, dst)
        changed += 1
    return changed


def run(cmd, cwd=BUILD):
    log = os.path.join(BUILD, 'c_unit_check.log')
    with open(log, 'a') as f:
        f.write('$ %s   (in %s)\n' % (' '.join(cmd), cwd))
        f.flush()
        if subprocess.run(cmd, cwd=cwd, stdout=f, stderr=subprocess.STDOUT).returncode != 0:
            with open(log, errors='replace') as r:
                print(r.read()[-3000:])
            raise SystemExit('FAIL: %s failed (the whole log: %s)' % (' '.join(cmd[:4]), log))


def make_value(name):
    """A variable of the top Makefile, expanded."""
    return subprocess.run(['make', '-s', '-f', 'Makefile', '-f', '-', 'c-unit-print'], cwd=BUILD, input='c-unit-print:\n\t@echo $(%s)\n' % name,
                          capture_output=True, text=True, check=True).stdout.strip()


def build():
    os.makedirs(BUILD, exist_ok=True)
    open(os.path.join(BUILD, 'c_unit_check.log'), 'w').close()
    print('%d files copied to %s' % (sync(), BUILD))
    jobs = '-j%d' % (os.cpu_count() or 2)
    if not os.path.exists(os.path.join(BUILD, 'config.status')):
        run(['./bootstrap.sh', 'tests'])
        run(CONFIGURE)
    run(['make', 'dbschema'])
    run(['make', jobs, '-C', 'src'])
    # the mock libraries, one directory at a time: `tests` itself would go on into every test directory
    run(['make', jobs, '-C', 'tests', 'SUBDIRS=.'])
    run(['make', jobs, '-C', os.path.join('tests', 'mocks')])
    # the wrap options of `make tests_build`
    flags = 'LDFLAGS=%s %s' % (make_value('LDFLAGS'), make_value('COMMON_WRAP_FUNCS'))
    for name in binaries():
        if os.path.exists(os.path.join(BUILD, TESTS, name)):
            os.unlink(os.path.join(BUILD, TESTS, name))      # linked again in each run
    run(['make', jobs, '-C', TESTS, flags, 'LIBS=%s' % make_value('LIBS')])


def binaries():
    return sorted(os.path.basename(p)[:-len('.yaml')] for p in glob.glob(os.path.join(REPO, TESTS, '*.yaml')))


def main():
    missing = [h for h in ('cmocka.h', 'yaml.h') if not os.path.exists(os.path.join('/usr/include', h))]
    if missing:
        print('missing headers: %s' % ', '.join(missing))
        return 2
    build()
    total, bad = 0, 0
    for name in binaries():
        with open(os.path.join(BUILD, TESTS, name + '.yaml'), encoding='utf-8') as f:
            cases = [c for c in yaml.compose_all(f, Loader=yaml.SafeLoader) if c is not None]
        for case in cases:      # the nodes are written out as they are: loading the values would rewrite times
            title = next((v.value for k, v in case.value if k.value == 'test case'), '?')
            p = subprocess.run(['./' + name], cwd=os.path.join(BUILD, TESTS), capture_output=True, timeout=600,
                               input=yaml.serialize(case, Dumper=yaml.SafeDumper, allow_unicode=True, explicit_start=True).encode())
            total += 1
            if p.returncode != 0:
                bad += 1
                print('FAIL: %s: %s\n%s' % (name, title, (p.stdout + p.stderr).decode(errors='replace')[-2000:]))
            else:
                print('ok: %s: %s' % (name, title))
    if not total:
        print('FAIL: no case was found in %s' % TESTS)
        return 1
    print('%d of %d checks passed' % (total - bad, total))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
