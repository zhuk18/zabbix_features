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


def required(js):
    """The required marks of the window: the labels with the asterisk and the inputs with aria-required, of the rows that are shown."""
    return js("""(() => { const f = %s, shown = e => e.offsetParent !== null; return {
        labels: Array.from(f.querySelectorAll('.form-grid > label.form-label-asterisk')).filter(shown).map(e => e.textContent.trim()),
        inputs: Array.from(f.querySelectorAll('[aria-required="true"]')).filter(shown).map(e => e.getAttribute('name') || e.id),
        hints: Array.from(f.querySelectorAll('.form-grid [id^="group_"], .form-grid [id^="field_"]:not(input)')).filter(shown).map(e => e.textContent.trim())}; })()""" % FORM)


def marks(macros, hints, type_input=True):
    """What required() gives for a type whose required or "one of" macros are `macros`."""
    return {'labels': (['Type'] if type_input else []) + macros, 'inputs': (['kind'] if type_input else []) + ['field[%s]' % m for m in macros], 'hints': hints}


LOCAL = ['{#IFINDEX}', '{#LOC_PORT_NUM}', '{#IFNAME}']
REMOTE = ['{#REM_CHASSIS}', '{#REM_MGMT_IP}', '{#REM_MAN_ADDRS}', '{#REM_SYSNAME}']
DEVICE = ['{#LOC_CHASSIS}', '{#LOC_CDP_DEVICE_ID}', '{#LOC_SYSNAME}']
ONE_OF = 'At least one of these: %s'
MARKS = {'neighbor': (LOCAL + REMOTE, [ONE_OF % ', '.join(LOCAL), ONE_OF % ', '.join(REMOTE)]), 'device': (DEVICE, [ONE_OF % ', '.join(DEVICE)]),
         'port': (['{#IFINDEX}'], ['({#SNMPINDEX} is accepted when {#IFINDEX} is absent)'])}


OTHER = {'neighbor': ['Source', 'Source macro', '{#LOC_PORT_ID}', '{#LOC_PORT_ID_TYPE}', '{#LOC_PORT_DESC}', '{#REM_CHASSIS_TYPE}', '{#REM_PORT}', '{#REM_PORT_TYPE}', '{#REM_PORT_DESC}',
                      '{#REM_SYS_CAP}', '{#LOC_CHASSIS}', '{#LOC_CHASSIS_TYPE}', '{#SOURCE}'],
         'device': ['{#LOC_CHASSIS_TYPE}', '{#LOC_SYS_CAP}'],
         'port': ['{#IFNAME}', '{#IFDESCR}', '{#IFALIAS}', '{#IFTYPE}', '{#IFMAC}', '{#IFADMINSTATUS}', '{#IFOPERSTATUS}', '{#IFSPEED}', '{#LOC_CHASSIS}', '{#LOC_CHASSIS_TYPE}']}
TAIL = ['Observation name', 'Observation key', 'Discover']


def hint(ws, js, label, name):
    """A real click on the help icon that is shown in the label: the text of the opened hint; a screenshot; the hint is closed again."""
    pos = js("""(() => { const l = Array.from(%s.querySelectorAll('.form-grid > label')).find(l => l.textContent.trim() === %s);
        const b = Array.from(l.querySelectorAll('button')).filter(b => b.offsetParent !== null); if (b.length !== 1) { return null; }
        b[0].scrollIntoView({block: 'center'}); const r = b[0].getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()""" % (FORM, json.dumps(label)))
    if pos is None:
        return None
    for kind in ('mouseMoved', 'mousePressed', 'mouseReleased'):
        ws.call('Input.dispatchMouseEvent', type=kind, x=pos['x'], y=pos['y'], button='left', clickCount=1)
    wait(js, "document.querySelector('.hintbox-wrap, .overlay-dialogue.wordbreak')", 'the hint of ' + label)
    text = js("document.querySelector('.hintbox-wrap, .overlay-dialogue.wordbreak').textContent.trim()")
    shot(ws, js, name)
    js("document.querySelector('.btn-overlay-close, .overlay-close-btn') && Array.from(document.querySelectorAll('.overlay-dialogue.wordbreak .btn-overlay-close, .overlay-dialogue.wordbreak .overlay-close-btn')).forEach(b => b.click())")
    wait(js, "!document.querySelector('.hintbox-wrap, .overlay-dialogue.wordbreak')", 'the hint is closed')
    return text


KEY_HELP = ('Tells Zabbix which observation from the previous value this row is. Rows with the same key are the same port or neighbor; a key that stops coming marks its row as lost. '
            'Use values that do not change between polls. Supports LLD macros. If empty, the default key is used:'
            'Port: {#IFINDEX}'
            'Neighbor, LLDP: {#LOC_PORT_NUM}/{#REM_CHASSIS_TYPE}/{#REM_CHASSIS}/{#REM_PORT}'
            'Neighbor, CDP: {#IFINDEX}/{#REM_SYSNAME}/{#REM_PORT}'
            'Device: device'
            'If the remote chassis (LLDP) or name (CDP) is missing, the default uses the management address, then the other identity.')


def hints(context, ws, js):
    text = hint(ws, js, 'Observation name', context + '_hint_name')
    check(text is not None and text.startswith('Name of each observation row') and text.endswith('the default name of the type is used.'), '%s: the help of the observation name' % context, text)
    text = hint(ws, js, 'Observation key', context + '_hint_key')
    check(text == KEY_HELP, '%s: the help of the observation key, with the defaults of every type' % context, text)      # the lines are blocks: textContent has no break between them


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
    for kind, name in (('2', 'neighbor'), ('5', 'device'), ('1', 'port')):
        js("(() => { const s = %s.querySelector('z-select[name=kind]'); s.value = '%s'; s.dispatchEvent(new Event('change')); })()" % (FORM, kind))
        got = required(js)
        check(got == marks(*MARKS[name]), '%s, %s: the type and the macros the row contract requires are marked (label asterisk, aria-required), with the hint of each group' % (context, name), got)
        got = [label for label in shown(js) if label]      # the row of a hint has an empty label
        check(got == ['Discovery rule', 'Type'] + MARKS[name][0] + OTHER[name] + TAIL, '%s, %s: the required macros right after Type, the rest below in its order, no headers' % (context, name), got)
        check(js("%s.querySelector('fieldset, legend') === null" % FORM), '%s, %s: no section header' % (context, name))
        shot(ws, js, '%s_form_create_%s' % (context, name))
    hints(context, ws, js)
    js("(() => { const s = %s.querySelector('z-select[name=kind]'); s.value = '5'; s.dispatchEvent(new Event('change')); })()" % FORM)
    labels = shown(js)
    check('Source' not in labels and '{#REM_PORT}' not in labels and '{#LOC_CHASSIS}' in labels, '%s: the type Device changes the mapping and hides the source' % context, labels)
    js("(() => { const s = %s.querySelector('z-select[name=kind]'); s.value = '1'; s.dispatchEvent(new Event('change')); })()" % FORM)
    check('{#IFNAME}' in shown(js), '%s: the type Port has its mapping' % context, shown(js))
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
    got = required(js)
    check(got == marks(*MARKS['port'], type_input=False), '%s: the edit form marks the macro of Port; the type is text, not marked' % context, got)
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
