#!/usr/bin/env python3
"""task 221 part 4 (LLD spec 2.32 §2.6): the page of topology prototypes, on a template and on a host: the tab in the navigation of a discovery rule, one button "Create topology prototype", the form in a
modal window (the type chosen on create, read-only after; the mapping of the type), add, edit, delete from the window and from the list, the line of a rule that has its prototype.
Own data ("Page topology prototype ..."), removed at the end. Needs ZBX_UI_USER and ZBX_UI_PASSWORD (a Super admin) and ZBX_TOKEN. `--shots DIR` writes the screenshots. Exit code 1 when a check fails."""
import base64, json, os, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

for var in ('ZBX_UI_USER', 'ZBX_UI_PASSWORD', 'ZBX_TOKEN'):
    if not os.environ.get(var):
        print('%s is needed' % var)
        sys.exit(2)
SHOTS = sys.argv[sys.argv.index('--shots') + 1] if '--shots' in sys.argv else None
PREFIX = 'Page topology prototype'
READY = "document.readyState === 'complete' && typeof ZABBIX !== 'undefined' && !!document.querySelector('form[name=topology_prototype]')"
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)[:600]))
    failed += 0 if condition else 1


def api(method, params):
    req = urllib.request.Request(P.BASE + 'api_jsonrpc.php', json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params, 'id': 1}).encode(),
                                 {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + os.environ['ZBX_TOKEN']})
    r = json.load(urllib.request.urlopen(req, timeout=60))
    if 'error' in r:
        raise SystemExit('API %s: %s' % (method, r['error']))
    return r['result']


def cleanup():
    for h in api('host.get', {'search': {'host': PREFIX}, 'output': ['hostid']}):
        api('host.delete', [h['hostid']])
    for t in api('template.get', {'search': {'host': PREFIX}, 'output': ['templateid']}):
        api('template.delete', [t['templateid']])
    for what in ('templategroup', 'hostgroup'):
        for g in api(what + '.get', {'filter': {'name': [PREFIX]}, 'output': ['groupid']}):
            api(what + '.delete', [g['groupid']])


def stored(ruleid):
    return api('topologyprototype.get', {'discoveryids': [ruleid], 'output': ['topology_prototypeid', 'kind', 'name_template', 'source'], 'selectFields': ['name', 'value']})


def shot(ws, js, name):
    if SHOTS:
        P.next_frames(js, 3)
        os.makedirs(SHOTS, exist_ok=True)
        with open(os.path.join(SHOTS, name + '.png'), 'wb') as f:
            f.write(base64.b64decode(ws.call('Page.captureScreenshot', format='png')['data']))


def wait(js, condition, what, seconds=30):
    end = time.time() + seconds
    while True:
        try:
            if js('!!(%s)' % condition):
                return
        except RuntimeError:      # the page is being replaced
            pass
        if time.time() > end:
            raise RuntimeError('not reached: ' + what)
        time.sleep(0.1)


def reloaded(js, do, condition, what):
    js('window.__before = 1')
    do()
    wait(js, "window.__before === undefined && %s && (%s)" % (READY, condition), what)


def click(js, selector):
    js("(() => { const e = document.querySelector(%s); if (e === null) { throw new Error('no element'); } e.click(); })()" % json.dumps(selector))


FORM = "document.querySelector('.overlay-dialogue #topology-prototype-form')"
TAB = "Array.from(document.querySelectorAll('nav ul li span, ul li span')).find(s => s.textContent.startsWith('Topology prototypes'))"
BUTTON = "document.getElementById('js-create')"
LINE = "document.body.textContent.includes('A discovery rule has one topology prototype.')"
ROWS = "document.querySelectorAll('form[name=topology_prototype] tbody input[type=checkbox]').length"


def shown(js):
    """The labels of the rows of the window that are shown."""
    return js("Array.from(%s.querySelectorAll('.form-grid > label')).filter(l => l.offsetParent !== null).map(l => l.textContent.trim())" % FORM)


def run(context, hostid, ruleid, cookie):
    action = 'topologyprototype.list&context=%s&parent_discoveryid=%s' % (context, ruleid)
    chrome, ws, js = P.open_page(cookie, 'tproto', 9300, action=action, ready=READY)
    js('window.confirm = () => true')
    check(js("%s !== null && %s.textContent.trim() === 'Create topology prototype'" % (BUTTON, BUTTON)), '%s: one button "Create topology prototype"' % context)
    check(js("!%s && !!(%s) && %s.classList.contains('selected') && %s.textContent.trim() === 'Topology prototypes'" % (LINE, TAB, TAB, TAB)),
          '%s: the tab "Topology prototypes" is selected, without a count; no line' % context, js("(%s) && (%s).textContent" % (TAB, TAB)))
    shot(ws, js, context + '_list_empty')

    click(js, '#js-create')
    wait(js, FORM, 'the window of a new prototype')
    check('Source' in shown(js) and '{#REM_PORT}' in shown(js), '%s: a new form has the type to choose and the mapping of Neighbor' % context, shown(js))
    js("(() => { const s = %s.querySelector('z-select[name=kind]'); s.value = '5'; s.dispatchEvent(new Event('change')); })()" % FORM)
    labels = shown(js)
    check('Source' not in labels and '{#REM_PORT}' not in labels and '{#LOC_CHASSIS}' in labels, '%s: the type Device changes the mapping and hides the source' % context, labels)
    js("(() => { const s = %s.querySelector('z-select[name=kind]'); s.value = '1'; s.dispatchEvent(new Event('change')); })()" % FORM)
    check('{#IFNAME}' in shown(js), '%s: the type Port has its mapping' % context, shown(js))
    shot(ws, js, context + '_form_create')
    js("%s.querySelector('[name=name_template]').value = 'port {#IFNAME}'" % FORM)
    reloaded(js, lambda: click(js, '.overlay-dialogue .js-submit'), ROWS + ' === 1', 'the list with the new prototype')
    got = stored(ruleid)
    check(len(got) == 1 and got[0]['kind'] == '1' and got[0]['name_template'] == 'port {#IFNAME}' and got[0]['fields'] == [], '%s: saved as type Port, without the inputs of other types' % context, got)
    check(js("%s === null && %s && %s.textContent.includes('1')" % (BUTTON, LINE, TAB)), '%s: no button, the line of one prototype per rule, the count on the tab' % context)
    check(js("document.querySelector('.msg-good') !== null"), '%s: the success message' % context)
    shot(ws, js, context + '_list_with_prototype')

    js('window.confirm = () => true')
    click(js, 'form[name=topology_prototype] tbody a')
    wait(js, FORM, 'the window of the prototype from its name')
    check(js("%s.querySelector('z-select[name=kind]') === null && %s.textContent.includes('Port')" % (FORM, FORM)), '%s: the type is read-only after the save' % context)
    shot(ws, js, context + '_form_edit')
    js("%s.querySelector('[name=name_template]').value = ''; %s.querySelector('[name=\"field[{#IFNAME}]\"]').value = '{#X}'" % (FORM, FORM))
    reloaded(js, lambda: click(js, '.overlay-dialogue .js-submit'), ROWS + ' === 1', 'the list after Update')
    got = stored(ruleid)
    check(got[0]['fields'] == [{'name': '{#IFNAME}', 'value': '{#X}'}] and got[0]['name_template'] == '', '%s: Update stores the change' % context, got)

    js('window.confirm = () => true')
    click(js, 'form[name=topology_prototype] tbody a')
    wait(js, FORM, 'the window again')
    reloaded(js, lambda: click(js, '.overlay-dialogue .js-delete'), ROWS + ' === 0 && ' + BUTTON + ' !== null', 'the list after Delete in the window')
    check(stored(ruleid) == [], '%s: Delete in the window deletes, the list is read again' % context)

    api('topologyprototype.create', [{'itemid': ruleid, 'kind': 2}])
    reloaded(js, lambda: js('location.reload()'), ROWS + ' === 1', 'the list with a prototype of the API')
    js('window.confirm = () => true')
    click(js, 'form[name=topology_prototype] tbody input[type=checkbox]')
    reloaded(js, lambda: click(js, '.js-massdelete'), ROWS + ' === 0', 'the list after Delete of the list')
    check(stored(ruleid) == [], '%s: Delete of the list deletes' % context)
    chrome.close()


cleanup()
try:
    cookie = P.login()
    tgroup = api('templategroup.create', {'name': PREFIX})['groupids'][0]
    hgroup = api('hostgroup.create', {'name': PREFIX})['groupids'][0]
    template = api('template.create', {'host': PREFIX + ' T', 'groups': [{'groupid': tgroup}]})['templateids'][0]
    host = api('host.create', {'host': PREFIX + ' H', 'groups': [{'groupid': hgroup}]})['hostids'][0]
    for context, hostid in (('template', template), ('host', host)):
        ruleid = api('discoveryrule.create', {'hostid': hostid, 'name': 'Page topology rule', 'key_': 'page.tp.%s' % context, 'type': 2, 'lifetime_type': 1,
                                              'enabled_lifetime_type': 1})['itemids'][0]
        run(context, hostid, ruleid, cookie)
finally:
    cleanup()
print('All checks passed' if not failed else '%d check(s) FAILED' % failed)
sys.exit(1 if failed else 0)
