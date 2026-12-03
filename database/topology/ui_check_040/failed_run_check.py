#!/usr/bin/env python3
"""Task 175 part 1 (D57 item 2; FR-C V-18 item 1.1, V-21): a failed run makes no blocking dialog on the topology page.

On R1, with the worker stopped. The page is opened with a counter of window.alert / confirm / prompt put in before its own script (Page.addScriptToEvaluateOnNewDocument: a call is counted and
returns at once, so a dialog cannot block the check). Then:
  1. the page polls a run: a run is requested in the run row, the page sees it (its poll loop runs), and a run that fails is made while it polls: one reporter is left monitored and
     `ingest.php --fail-pass-b <hostid>` (the failure hook of the tests of the run) ends the run with the status error, as in lab/api_stage4b_check.py;
  2. no dialog was opened; the run row says error; the Last run view says the run failed;
  3. the page opened again with the last run `error`: no dialog, no error box (page_shot raises on one), the graph is drawn;
  4. a normal run (lab/php/executor_cli.php) puts the run row back to done; the hosts and the run request are as they were.
Screenshot 175-failed-run.png (the graph page with the last run failed) in --shots. Needs ZBX_UI_USER, ZBX_UI_PASSWORD, google-chrome and R1. Exit code 1 when a check fails."""
import argparse, base64, json, os, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
ap = argparse.ArgumentParser()
ap.add_argument('--shots', default=tempfile.gettempdir())
args = ap.parse_args()
INGEST = os.path.join(HERE, '..', 'discovery', 'ingest.php')
EXECUTOR = os.path.join(HERE, '..', 'lab', 'php', 'executor_cli.php')
COUNTER = """window.__dialogs = []; for (const name of ['alert', 'confirm', 'prompt']) { window[name] = (text) => { window.__dialogs.push(name + ': ' + text); return name === 'confirm' ? false : null; }; }"""
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


def sql(statement):
    return subprocess.run(['mysql', '-N', '-uzabbix', 'zabbix', '-e', statement], capture_output=True, text=True).stdout.strip()


def rows(statement):
    return [line.split('\t') for line in sql(statement).split('\n') if line]


def shot(ws, name):
    path = os.path.join(args.shots, name)
    with open(path, 'wb') as f:
        f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png')['data']))
    print('  screenshot: %s' % path)


def open_counted(cookie, action, ready):
    """The counter must be in place before the topology page runs (a dialog at its first load blocks the browser): a page of Zabbix without the topology script is opened first."""
    chrome, ws, js = P.open_page(cookie, 'failedrun', 9880, action='userprofile.edit', ready="document.readyState === 'complete'")
    ws.call('Page.addScriptToEvaluateOnNewDocument', source=COUNTER)
    ws.call('Page.navigate', url=P.BASE + 'zabbix.php?action=' + action)
    P.until(js, "location.search.includes(%s) && document.readyState === 'complete' && Array.isArray(window.__dialogs) && (%s)" % (json.dumps(action.split('&')[0]), ready),
            'the page %s is loaded with the dialog counter' % action)
    return chrome, ws, js


def failed_run():
    """A run that ends with the status error (lab/api_stage4b_check.py 1d): one reporter is left monitored, its pass B fails by the test hook."""
    hosts = rows("select h.hostid, h.status from hosts h join topo_lld_snapshot s on s.hostid = h.hostid group by h.hostid, h.status order by h.hostid")
    keep, others = hosts[0][0], [h for h in hosts[1:]]
    sql("update hosts set status = 1 where hostid in (%s)" % ','.join(h[0] for h in others))
    try:
        out = subprocess.run(['php', INGEST, '--fail-pass-b', keep], capture_output=True, text=True, timeout=600)
    finally:
        for status in {h[1] for h in others}:
            sql("update hosts set status = %s where hostid in (%s)" % (status, ','.join(h[0] for h in others if h[1] == status)))
    return out.returncode


cookie = P.login()
saved = rows("select requested_at, requested_by, requested_reason from topo_run where id = 1")[0] + ['', '']
graph_ready = "!!document.querySelector('.topology-graph svg, svg')"
try:
    print('=== 1. the page polls a run that fails ===')
    chrome, ws, js = open_counted(cookie, 'topology.view' + P.r1_filter(), graph_ready)
    sql("update topo_run set requested_at = unix_timestamp(), requested_by = '', requested_reason = 'timer' where id = 1")
    P.until(js, 'view.ingest_polling === true', 'the page sees the waiting request and polls the run (within its 30 s refresh)', timeout=60)
    code = failed_run()
    # a request that waits keeps the page polling (the server's timer can make one at any time): none may wait, so that the poll ends on the status error, the path that showed the alert
    sql("update topo_run set requested_at = 0, requested_by = '', requested_reason = '' where id = 1")
    check(code == 1 and sql("select status from topo_run where id = 1") == 'error', 'the run failed (exit code %d) and the run row says error' % code)
    P.until(js, 'view.ingest_polling === false', 'the page has seen the end of the run', timeout=60)
    time.sleep(2)
    dialogs = js('window.__dialogs')
    check(dialogs == [], 'no alert, confirm or prompt while the run failed', dialogs)
    shot(ws, '175-failed-run.png')
    chrome.close()

    print('=== 2. the Last run view says the run failed ===')
    chrome, ws, js = open_counted(cookie, 'topology.view&view=lastrun', "document.readyState === 'complete'")
    text = js('document.body.innerText')
    check('failed' in text.lower(), 'the Last run view shows the status failed (FR-C V-18 item 1.1)', text[:300])
    check(js('window.__dialogs') == [], 'no dialog on the Last run view', js('window.__dialogs'))
    chrome.close()

    print('=== 3. the page opened with the last run error ===')
    chrome, ws, js = open_counted(cookie, 'topology.view' + P.r1_filter(), graph_ready)
    time.sleep(5)
    check(js('window.__dialogs') == [], 'no dialog at the load of the page (the last run is error)', js('window.__dialogs'))
    check(js("document.querySelectorAll('.msg-bad').length") == 0, 'no error box')
    check(js("document.querySelectorAll('svg g.node, svg .topology-node, svg circle, svg rect').length") > 0, 'the graph is drawn')
    chrome.close()
finally:
    out = subprocess.run(['php', EXECUTOR, 'run'], capture_output=True, text=True, timeout=600)
    sql("update topo_run set requested_at = %s, requested_by = '%s', requested_reason = '%s' where id = 1" % (saved[0] or '0', saved[1], saved[2]))
check(sql("select status from topo_run where id = 1") == 'done', 'a normal run puts the run row back to done')
print('\n%s' % ('All checks passed.' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
