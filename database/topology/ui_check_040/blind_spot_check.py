#!/usr/bin/env python3
"""Task 137 part 2 (C-197; topology-1-model.md §4.8 "Blind spot", §12.2 badges; from task 128 parts 3 and 4): the page shows the blind-spot badge, not an outage.

The page is the real page of the office stand (R1). Three reporters of R1 are moved to the lab proxy through the API (as `lab/proxy_check.py` does; the same `setup/lab-proxy.sh`), then:
  - the proxy is stopped; when the server sees it offline, the page is opened: the three hosts have `blind_spot` and carry the badge "?" ("Monitoring blind spot: the proxy for this host is unreachable,
    this does not mean the host itself is down"); no problem is raised for them, so no outage severity is on them (a blind spot is not an outage);
  - the proxy is started again; when the server sees it online, a new page has no blind spot: no badge.
At the end the hosts are monitored directly again and the proxy is stopped (R1 as it was; run `labsim run R1 --reset` and `up R1` after it if the Devices changed: the move changes the segment).
Needs ZBX_TOKEN, ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and the lab proxy (setup/lab-proxy.sh create). Exit code 1 when a check fails, 2 when it cannot run."""
import json, os, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), 'lab'))
import page_shot as P  # noqa: E402
from labsim import zbx  # noqa: E402

if not all(os.environ.get(v) for v in ('ZBX_TOKEN', 'ZBX_UI_USER', 'ZBX_UI_PASSWORD')):
    print('ZBX_TOKEN, ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
PROXY_SCRIPT = os.path.join(os.path.dirname(HERE), 'lab', 'setup', 'lab-proxy.sh')
MOVED = ['SW13-10-ACC-6000-48G', 'SW17-09-ACC-2530-48G', 'SW21-07-ACC-2530-48G']
URL = os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
api = zbx.Api(URL, os.environ['ZBX_TOKEN'])
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail, default=str)))
    failed += 0 if condition else 1


def proxy_script(*args):
    return subprocess.run([PROXY_SCRIPT] + list(args), capture_output=True, text=True, timeout=300)


def wait(condition, what, timeout=300):
    end = time.time() + timeout
    while time.time() < end:
        if condition():
            return True
        time.sleep(3)
    check(False, what)
    return False


def move(proxyid):
    for h in api.call('host.get', {'filter': {'host': MOVED}, 'output': ['hostid']}):
        api.call('host.update', {'hostid': h['hostid'], 'monitored_by': '1' if proxyid else '0', **({'proxyid': proxyid} if proxyid else {})})


def page_state(cookie, tag):
    """What a freshly opened page knows of the three hosts: the flag, the severity, and the badge groups that are drawn for blind-spot hosts."""
    chrome, ws, js = P.open_page(cookie, tag, 9740)
    try:
        js("document.getElementById('topology-legend').style.display = 'none'")
        P.idle(js)
        return js("""(() => {
            const nodes = Array.from(view.nodes.values()).filter(n => n.type === 'host' && %s.includes(n.label));
            const drawn = Array.from(document.querySelectorAll('#topology-canvas g.topology-badge')).filter(g => g.textContent.trim() === '?');
            return {hosts: nodes.map(n => ({label: n.label, blind_spot: !!n.blind_spot, severity: n.severity_name || null})),
                    badges: drawn.length, flagged: Array.from(view.nodes.values()).filter(n => n.type === 'host' && n.blind_spot).length};
        })()""" % json.dumps(MOVED))
    finally:
        chrome.close()


proxy = api.call('proxy.get', {'filter': {'name': ['lab-proxy']}, 'output': ['proxyid']})
if not proxy:
    print('the proxy lab-proxy does not exist: run lab/setup/lab-proxy.sh create')
    sys.exit(2)
proxyid = proxy[0]['proxyid']


def proxy_state():
    return api.call('proxy.get', {'proxyids': [proxyid], 'output': ['state']})[0]['state']      # 2 online, 1 offline


cookie = P.login()
try:
    check(proxy_script('start').returncode == 0, 'the proxy starts')
    wait(lambda: proxy_state() == '2', 'the server sees the proxy online', 120)
    move(proxyid)
    time.sleep(15)
    state = page_state(cookie, 'blind-up')
    check(state['flagged'] == 0 and state['badges'] == 0, 'the proxy is up: no blind-spot flag and no "?" badge on the page', state)
    check(proxy_script('stop').returncode == 0, 'the proxy is stopped')
    if wait(lambda: proxy_state() == '1', 'the server sees the proxy offline'):
        state = page_state(cookie, 'blind-down')
        hosts = {h['label']: h for h in state['hosts']}
        check(sorted(hosts) == sorted(MOVED) and all(h['blind_spot'] for h in hosts.values()), 'proxy offline: the three hosts, and only they, have the blind-spot flag (%d flagged)' % state['flagged'], state)
        check(state['flagged'] == len(MOVED), 'no other host is flagged', state)
        check(state['badges'] >= 1, 'the badge "?" is drawn on the hosts that the view draws (%d badges; a host inside a folded group has none until it is unfolded)' % state['badges'], state)
        check(all(not h['severity'] for h in hosts.values()), 'no outage on the three hosts: no problem severity (a blind spot is not an outage)', state)
    check(proxy_script('start').returncode == 0, 'the proxy starts again')
    if wait(lambda: proxy_state() == '2', 'the server sees the proxy online again'):
        state = page_state(cookie, 'blind-back')
        check(state['flagged'] == 0 and state['badges'] == 0, 'after the start the badge is gone', state)
finally:
    move(None)
    proxy_script('stop')
print('All blind spot checks passed.' if failed == 0 else '%d blind spot checks FAILED.' % failed)
sys.exit(1 if failed else 0)
