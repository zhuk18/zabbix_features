#!/usr/bin/env python3
"""standalone_check.py — nothing outside database/topology needs a file of it (task 241, parts 3 and 6).

    standalone_check.py references   no line outside the directory names it, comments excepted
    standalone_check.py build        the tree without the directory configures (with the flags of this tree) and compiles
    standalone_check.py page         a copy of ui/ alone serves the topology page and topologydevice.get (ZBX_UI_USER, ZBX_UI_PASSWORD)

All three read the working tree (the tracked files), not the last commit. `build` takes some minutes and about 1 GB under STANDALONE_TMP
(default ~/work; not /tmp, which is in memory). `page` puts the copy beside this tree, under the document root, and removes it.
"""
import http.cookiejar
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.parse
import urllib.request

REPO = os.path.realpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..'))
NAME = 'database/topology'
# CLAUDE.md and .claude/ are instructions to people and tools, not a part of the product
EXCLUDED = (':!' + NAME, ':!CLAUDE.md', ':!.claude')
SLASH_COMMENTS = ('.c', '.h', '.php', '.js', '.scss', '.css')


def tracked(*paths):
    out = subprocess.run(['git', '-C', REPO, 'ls-files', '-z', '--', *paths], capture_output=True, check=True).stdout
    return [p for p in out.decode().split('\0') if p and os.path.lexists(os.path.join(REPO, p))]


def is_comment(path, line):
    text = line.strip()
    if path.endswith(SLASH_COMMENTS):
        return text.startswith(('*', '/*', '//'))
    return text.startswith('#')


def references():
    found = subprocess.run(['git', '-C', REPO, 'grep', '-nIF', NAME, '--', '.', *EXCLUDED], capture_output=True, text=True)
    if found.returncode not in (0, 1):
        sys.exit('git grep failed: ' + found.stderr)
    lines = [entry.split(':', 2) for entry in found.stdout.splitlines()]
    bad = [(path, number, line) for path, number, line in lines if not is_comment(path, line)]
    for path, number, line in bad:
        print('FAIL: %s:%s names %s outside a comment: %s' % (path, number, NAME, line.strip()[:160]))
    print('%d lines outside %s name it, %d of them are not comments' % (len(lines), NAME, len(bad)))
    return 1 if bad else 0


def copy_files(files, target):
    for name in files:
        destination = os.path.join(target, name)
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        shutil.copy2(os.path.join(REPO, name), destination, follow_symlinks=False)


def build():
    flags = subprocess.run([os.path.join(REPO, 'config.status'), '--config'], capture_output=True, text=True, check=True).stdout
    flags = [f for f in shlex.split(flags) if not f.startswith('--prefix=')]
    base = os.environ.get('STANDALONE_TMP', os.path.expanduser('~/work'))
    with tempfile.TemporaryDirectory(prefix='zbx-standalone-', dir=base) as tree:
        copy_files(tracked('.', ':!' + NAME), tree)
        if os.path.exists(os.path.join(tree, NAME)):
            sys.exit('FAIL: the copy has ' + NAME)
        for command in (['./bootstrap.sh'], ['./configure', *flags], ['make', '-j%d' % os.cpu_count()]):
            done = subprocess.run(command, cwd=tree, capture_output=True, text=True, errors='replace')
            if done.returncode != 0:
                print((done.stdout + done.stderr)[-4000:])
                print('FAIL: %s without %s' % (command[0], NAME))
                return 1
            print('ok: %s' % command[0])
        for binary in ('src/zabbix_server/zabbix_server', 'src/zabbix_proxy/zabbix_proxy', 'src/zabbix_agent/zabbix_agentd'):
            if not os.path.isfile(os.path.join(tree, binary)):
                print('FAIL: no %s' % binary)
                return 1
    print('ok: the tree without %s compiles' % NAME)
    return 0


def page():
    user, password = os.environ['ZBX_UI_USER'], os.environ['ZBX_UI_PASSWORD']
    with tempfile.TemporaryDirectory(prefix='zbx-ui-only-', dir=os.path.dirname(REPO)) as copy:
        os.chmod(copy, 0o755)  # the web server reads it
        copy_files(tracked('ui') + ['ui/conf/zabbix.conf.php'], copy)
        url = 'http://localhost/%s/ui/' % os.path.basename(copy)
        jar = http.cookiejar.CookieJar()
        opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
        login = urllib.parse.urlencode({'name': user, 'password': password, 'autologin': '1', 'enter': 'Sign in'}).encode()
        opener.open(url + 'index.php', login, timeout=60).read()
        html = opener.open(url + 'zabbix.php?action=topology.view', timeout=60).read().decode('utf-8', 'replace')
        failed = 0
        errors = re.findall(r'(?:Fatal error|Warning</b>|Uncaught |Failed to open stream|class="[^"]*\bmsg-bad\b)[^\n]{0,200}', html)
        if 'topology-canvas' not in html or errors:
            print('FAIL: the topology page of the copy: canvas %s, errors %s' % ('topology-canvas' in html, errors[:3]))
            failed += 1
        else:
            print('ok: the topology page of the copy opens without an error')
        for script in re.findall(r'src="([^"]*topology[^"]*\.js[^"]*)"', html):
            opener.open(url + script.replace('&amp;', '&'), timeout=60).read()
            print('ok: the copy serves %s' % script.split('?')[0])

        def api(method, params, token=None):
            headers = {'Content-Type': 'application/json-rpc'}
            if token:
                headers['Authorization'] = 'Bearer ' + token
            body = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': method, 'params': params}).encode()
            request = urllib.request.Request(url + 'api_jsonrpc.php', body, headers)
            answer = json.loads(urllib.request.urlopen(request, timeout=60).read())
            if 'error' in answer:
                sys.exit('FAIL: %s on the copy: %s' % (method, answer['error'].get('data')))
            return answer['result']

        session = api('user.login', {'username': user, 'password': password})
        try:
            devices = api('topologydevice.get', {'output': 'extend'}, session)
        finally:
            api('user.logout', [], session)
        print('ok: topologydevice.get on the copy answers with %d Devices' % len(devices))
    return 1 if failed else 0


if __name__ == '__main__':
    modes = {'references': references, 'build': build, 'page': page}
    if len(sys.argv) != 2 or sys.argv[1] not in modes:
        sys.exit(__doc__)
    sys.exit(modes[sys.argv[1]]())
