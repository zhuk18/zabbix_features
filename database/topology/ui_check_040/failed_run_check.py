#!/usr/bin/env python3
"""Task 175 part 1 (D57 item 2; FR-C V-18 item 1.1, V-21): a failed run makes no blocking dialog on the topology page.

On R1, with the worker stopped. The page is opened with a counter of window.alert / confirm / prompt put in before its own script (Page.addScriptToEvaluateOnNewDocument: a call is counted and
returns at once, so a dialog cannot block the check). Then:
  1. the page polls a run: a run is requested in the run row while the automatic runs are stopped (the server leaves the request, the page sees it and polls), a database trigger that refuses the
     run's write to a device node is made, and the stop is taken off: the run of the server ends with the status error (task 223: the PHP ingest of before does not read the schema);
  2. no dialog was opened; the run row says error; the Last run view says the run failed;
  3. the page opened again with the last run `error`: no dialog, no error box (page_shot raises on one), the graph is drawn;
  4. with the trigger gone and the attributes of the Devices put back, a normal run of the server puts the run row back to done; the Devices, the stop of the automatic runs and the run request are as
     they were.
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
TRIGGER = 'topo_t_failed_run'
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


def wait_status(status, timeout=240):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if sql("select status from topo_run where id = 1") == status:
            return True
        time.sleep(0.5)
    return False


def failed_run():
    """The waiting request is let through to a run that cannot write: it ends with the status error."""
    # task 233: the attrs of the Devices are kept and put back at the end: the run writes back only the Devices that a snapshot reports, so a Device that nothing reports any more (the old NA12501003431
    # of R1) would stay with empty attrs and the checks after this one could not find it
    sql("drop table if exists topo_t_failed_run_attrs")
    sql("create table topo_t_failed_run_attrs as select id, attrs from topo_nodes where type = 'device'")
    # the device nodes with empty attributes: the run has to write them back, and the trigger refuses the write (the normal run at the end writes them)
    sql("update topo_nodes set attrs = '{}' where type = 'device'")
    sql("create trigger %s before update on topo_nodes for each row signal sqlstate '45000' set message_text = 'test: the run fails'" % TRIGGER)
    sql("update topo_run set automatic_runs_stopped = 0 where id = 1")
    return wait_status('error')


cookie = P.login()
saved = rows("select requested_at, automatic_runs_stopped, requested_by, requested_reason from topo_run where id = 1")[0] + ['', '']
DEVICES = "select id, coalesce(json_value(attrs, '$.sysname'), '(none)') from topo_nodes where type = 'device' order by id"
devices_before = rows(DEVICES)
graph_ready = "!!document.querySelector('.topology-graph svg, svg')"
try:
    # no run of the server may be on its way when the check starts (it would end with the alert of a run that is done): the automatic runs are stopped, and a run that is active is waited for
    sql("update topo_run set automatic_runs_stopped = 1 where id = 1")
    deadline = time.time() + 600
    while time.time() < deadline and sql("select status from topo_run where id = 1") == 'running':
        time.sleep(1)
    sql("update topo_run set requested_at = 0, requested_by = '', requested_reason = '' where id = 1")
    print('=== 1. the page polls a run that fails ===')
    chrome, ws, js = open_counted(cookie, 'topology.view' + P.r1_filter(), graph_ready)
    sql("update topo_run set automatic_runs_stopped = 1, requested_at = unix_timestamp(), requested_by = '', requested_reason = 'timer' where id = 1")
    P.until(js, 'view.ingest_polling === true', 'the page sees the waiting request and polls the run (within its 30 s refresh)', timeout=60)
    failed_status = failed_run()
    # a request that waits keeps the page polling (the server's timer can make one at any time): none may wait, so that the poll ends on the status error, the path that showed the alert
    sql("update topo_run set requested_at = 0, requested_by = '', requested_reason = '' where id = 1")
    check(failed_status, 'the run failed and the run row says error', sql("select status from topo_run where id = 1"))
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
    # task 240_fix item 4: no run may see a Device with empty attributes: a run cannot match such a Device and makes a second one (a key-less MikroTik of R1). So the runs of the server are kept out,
    # one that is active is waited for, the trigger goes, the attributes are put back, and only then the normal run is requested (a user request is taken while the automatic runs are stopped)
    sql("update topo_run set automatic_runs_stopped = 1, requested_at = 0, requested_by = '', requested_reason = '' where id = 1")
    deadline = time.time() + 600
    while time.time() < deadline and sql("select status from topo_run where id = 1") == 'running':
        time.sleep(1)
    sql("drop trigger if exists %s" % TRIGGER)
    sql("update topo_nodes n join topo_t_failed_run_attrs b on b.id = n.id set n.attrs = b.attrs where n.type = 'device'")
    sql("drop table if exists topo_t_failed_run_attrs")
    sql("update topo_run set requested_at = unix_timestamp(), requested_by = 'Admin', requested_reason = 'user' where id = 1")
    normal = wait_status('done')
    sql("update topo_run set automatic_runs_stopped = %s, requested_at = %s, requested_by = '%s', requested_reason = '%s' where id = 1" % (saved[1] or '0', saved[0] or '0', saved[2], saved[3]))
devices_after = rows(DEVICES)
check(devices_after == devices_before, 'the same Devices before and after the check (%d, then %d)' % (len(devices_before), len(devices_after)),
        [d for d in devices_before + devices_after if d not in devices_before or d not in devices_after][:10])
check(normal, 'a normal run puts the run row back to done', sql("select status from topo_run where id = 1"))
print('\n%s' % ('All checks passed.' if not failed else '%d FAILED' % failed))
sys.exit(1 if failed else 0)
