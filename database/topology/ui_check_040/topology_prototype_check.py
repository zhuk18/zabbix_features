#!/usr/bin/env python3
"""task 221 part 4 (LLD spec 2.32 §2.6): the page of topology prototypes, on a template and on a host: the tab in the navigation of a discovery rule, one button "Create topology prototype", the form in a
modal window (task 223: no type, a block per section with a box that adds or removes it, the marks and hints inside each block), add, edit, delete from the window and from the list, the line of a rule
that has its prototype, the sections in the list.
Task 222 (D118 item 10): the same on a discovery rule prototype, also one below another; the read-only list of a discovered rule prototype (made by LLD from a value of zabbix_sender: the server
must run); "Update" of an inherited prototype.
Own data ("Page topology prototype ..."), removed at the end. Needs ZBX_UI_USER and ZBX_UI_PASSWORD (a Super admin) and ZBX_TOKEN. `--shots DIR` writes the screenshots. Exit code 1 when a check fails."""
import base64, json, os, subprocess, sys, time, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

for var in ('ZBX_UI_USER', 'ZBX_UI_PASSWORD', 'ZBX_TOKEN'):
    if not os.environ.get(var):
        print('%s is needed' % var)
        sys.exit(2)
SHOTS = sys.argv[sys.argv.index('--shots') + 1] if '--shots' in sys.argv else None
PREFIX = 'Page topology prototype'
SENDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..', 'bin', 'zabbix_sender')
READY = "document.readyState === 'complete' && typeof ZABBIX !== 'undefined' && !!document.querySelector('form[name=topology_prototype]')"
DESCRIPTION = 'Page topology description: line 1\nline 2, \u00fc <b>not markup</b> & "quotes"'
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
    return api('topologyprototype.get', {'discoveryids': [ruleid], 'output': ['topology_prototypeid'], 'selectSections': ['section', 'source', 'name_template', 'fields']})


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


def marks(section, macros, hints):
    """What required() gives for a block whose required or "one of" macros are `macros`."""
    return {'labels': macros, 'inputs': ['sections[%d][field][%s]' % (section, m) for m in macros], 'hints': hints}


def tick(js, section):
    """A click on the box of the block of a section."""
    click(js, '.overlay-dialogue #section_%d' % section)


def go(js, label):
    """A click on the header of a tab of the window; waits until the tab is the active one."""
    js("(() => { const a = Array.from(%s.querySelectorAll('.ui-tabs-nav a')).find(a => a.textContent.trim() === %s); if (!a) { throw new Error('no tab'); } a.click(); })()" % (FORM, json.dumps(label)))
    wait(js, "(() => { const t = %s.querySelector('.ui-tabs-active a'); return t && t.textContent.trim() === %s; })()" % (FORM, json.dumps(label)), 'the tab ' + label)
    time.sleep(0.2)


def active(js):
    return js("(%s.querySelector('.ui-tabs-active a') || {textContent: ''}).textContent.trim()" % FORM)


def tab_headers(js):
    return js("Array.from(%s.querySelectorAll('.ui-tabs-nav a')).map(a => a.textContent.trim())" % FORM)


def enabled_inputs(js):
    """The inputs of every tab that can be changed (a tab that is not shown counts too)."""
    return js("Array.from(%s.querySelectorAll('input:not([type=hidden]), z-select')).filter(e => !e.disabled).map(e => e.getAttribute('name'))" % FORM)


def open_mapping(js, section):
    """D132: the field mapping of a section is folded; "Change" opens the table of all fields (nothing happens when it is open)."""
    js("""(() => { const t = %s.querySelector('#topology-section-tab-%d'), row = t.querySelector('.js-mapping-row');
        if (row !== null && row.offsetParent === null) { t.querySelector('.js-mapping-toggle').click(); } })()""" % (FORM, section))
    time.sleep(0.2)


def summary(js, section):
    return js("%s.querySelector('#topology-section-tab-%d .js-mapping-summary').textContent.trim()" % (FORM, section))


def table_shown(js, section):
    return js("(() => { const r = %s.querySelector('#topology-section-tab-%d .js-mapping-row'); return r !== null && r.offsetParent !== null; })()" % (FORM, section))


def set_input(js, section, macro, value):
    js("""(() => { const i = %s.querySelector('[name="sections[%d][field][%s]"]'); i.value = %s; i.dispatchEvent(new Event('input', {bubbles: true})); })()""" % (FORM, section, macro, json.dumps(value)))


def click_unused(js, section, macro):
    js("%s.querySelector('[name=\"sections[%d][unused][%s]\"]').click()" % (FORM, section, macro))


def tab_off(js, section):
    """The tab of a section that is off: the line "This section is off." is shown (or not), and which inputs of the tab are enabled."""
    return js("""(() => { const t = %s.querySelector('#topology-section-tab-%d');
        return {line: Array.from(t.querySelectorAll('.js-section-off')).filter(e => e.offsetParent !== null).map(e => e.textContent.trim()).filter(x => x),
                enabled: Array.from(t.querySelectorAll('input, z-select')).filter(e => !e.disabled).length, all: t.querySelectorAll('input, z-select').length}; })()""" % (FORM, section))


def sections_of(got):
    return {int(x['section']): x for x in got[0]['sections']} if got else {}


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
TAIL = ['Observation name', 'Observation key']
# the blocks in their order: section, title, key of MARKS and OTHER
BLOCKS = ((5, 'Device', 'device'), (1, 'Ports', 'port'), (2, 'Neighbors', 'neighbor'))
TABS = ['Topology prototype', 'Device', 'Ports', 'Neighbors']      # LLD spec 2.36 section 2.6 (D124): the first tab and a tab of each section


def hint(ws, js, label, name):
    """A real click on the help icon that is shown in the label: the text of the opened hint; a screenshot; the hint is closed again."""
    find = """(() => { const l = Array.from(%s.querySelectorAll('.form-grid > label')).find(l => l.offsetParent !== null && l.textContent.trim() === %s);
        const b = Array.from(l.querySelectorAll('button')).filter(b => b.offsetParent !== null); if (b.length !== 1) { return null; }
        b[0].scrollIntoView({block: 'center'}); const r = b[0].getBoundingClientRect(); return {x: r.left + r.width / 2, y: r.top + r.height / 2}; })()""" % (FORM, json.dumps(label))
    opened = "document.querySelector('.hintbox-wrap, .overlay-dialogue.wordbreak')"
    for attempt in (1, 2, 3):      # a click that lands before the scrolled form has settled opens nothing: measured again and clicked again
        if js(find) is None:
            return None
        time.sleep(0.3)
        pos = js(find)
        for kind in ('mouseMoved', 'mousePressed', 'mouseReleased'):
            ws.call('Input.dispatchMouseEvent', type=kind, x=pos['x'], y=pos['y'], button='left', clickCount=1)
        try:
            wait(js, opened, 'the hint of ' + label, seconds=10)
            break
        except RuntimeError:
            if attempt == 3:
                raise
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


def listed(js):
    """What the list offers to change: the button, the line, the checkboxes that are enabled, the mass delete."""
    return js("""({button: !!document.getElementById('js-create'), line: %s, enabled: document.querySelectorAll('form[name=topology_prototype] tbody input[type=checkbox]:not([disabled])').length,
        rows: %s, mass_delete: !!document.querySelector('.js-massdelete'), tab: (%s) ? (%s).textContent.replace(/\\s/g, ' ') : null})""" % (LINE, ROWS, TAB, TAB))


def discovered(context_name, parent_name, ruleid, cookie):
    """The page of a rule prototype that LLD made: the list is read only, the window has nothing to change."""
    print('=== %s ===' % context_name)
    chrome, ws, js = P.open_page(cookie, 'tproto', 9300, action='topologyprototype.list&context=host&parent_discoveryid=%s' % ruleid, ready=READY)
    got = listed(js)
    check(got['rows'] == 1 and not got['button'] and not got['line'] and got['enabled'] == 0 and not got['mass_delete'] and got['tab'] == 'Topology prototypes 1',
          '%s: the tab with its count, the list read only: no button, no line, no delete' % context_name, got)
    shot(ws, js, context_name + '_list_read_only')
    click(js, 'form[name=topology_prototype] tbody a')
    wait(js, FORM, 'the window')
    state = {'inputs': enabled_inputs(js), 'tabs': tab_headers(js), 'buttons': js("Array.from(document.querySelectorAll('.overlay-dialogue-footer button')).map(b => b.textContent.trim())")}
    check(state == {'inputs': [], 'tabs': TABS, 'buttons': ['Cancel']}, '%s: nothing of the prototype can be changed on any tab; Cancel only' % context_name, state)
    chrome.close()


def inherited(ruleid, cookie):
    """A prototype that a host has from its template: only "discover" can be changed, and Update stores it."""
    print('=== inherited ===')
    chrome, ws, js = P.open_page(cookie, 'tproto', 9300, action='topologyprototype.list&context=host&parent_discoveryid=%s' % ruleid, ready=READY)
    click(js, 'form[name=topology_prototype] tbody a')
    wait(js, FORM, 'the window of the inherited prototype')
    state = enabled_inputs(js)
    check(state == ['discover'] and tab_headers(js) == TABS, 'inherited: every tab is read only, only "discover" (first tab) can be changed', [state, tab_headers(js)])
    got = js("(() => { const d = %s.querySelector('textarea[name=description]'); return d === null ? null : [d.value, d.readOnly]; })()" % FORM)
    check(got is not None and [got[0].replace('\r\n', '\n'), got[1]] == [DESCRIPTION, True], 'inherited: Description shows the text of the template prototype and is read only (D127)', got)
    shot(ws, js, 'inherited_form_description')
    go(js, 'Ports')
    check(summary(js, 1) == 'Field mapping: default macros of the section' and not table_shown(js, 1), 'inherited: the mapping is folded the same way', summary(js, 1))
    click(js, '.overlay-dialogue #topology-section-tab-1 .js-mapping-toggle')
    check(table_shown(js, 1) and js("Array.from(%s.querySelectorAll('#topology-section-tab-1 .js-mapping-input')).every(i => i.disabled)" % FORM)
          and js("%s.querySelector('#topology-section-tab-1 .js-mapping-reset').offsetParent === null" % FORM), 'inherited: Change shows the table read only, no Reset', table_shown(js, 1))
    shot(ws, js, 'inherited_form_mapping')
    go(js, 'Topology prototype')
    check(all(len(tab_off(js, n)['line']) == 0 or tab_off(js, n)['enabled'] == 0 for n in (1, 2, 5)), 'inherited: no input of a section tab can be changed')
    click(js, '.overlay-dialogue [name=discover]')
    reloaded(js, lambda: click(js, '.overlay-dialogue .js-submit'), ROWS + ' === 1', 'the list after Update of the inherited prototype')
    got = stored(ruleid)
    check(len(got) == 1 and api('topologyprototype.get', {'discoveryids': [ruleid], 'output': ['discover']})[0]['discover'] == '1' and js("document.querySelector('.msg-good') !== null"),
          'inherited: Update stores "discover"', got)
    chrome.close()


def rule_list(context, hostid, ruleid, cookie):
    """The list of discovery rules (Dima, 2026-12-18): no column "Topology sections"; the column "Topology prototypes" has the link and the count, as the other prototype columns."""
    name = context + '_rule_list'
    print('=== %s ===' % name)
    api('topologyprototype.create', [{'itemid': ruleid, 'sections': [{'section': 1}, {'section': 2}]}])
    chrome, ws, js = P.open_page(cookie, 'tproto', 9300, width=1600, height=900, action='lldrule.list&context=%s&filter_set=1&filter_hostids[]=%s' % (context, hostid),
                                 ready="document.readyState === 'complete' && !!document.querySelector('form[name=discovery] tbody tr, table tbody tr')")
    head = js("Array.from(document.querySelectorAll('table thead th')).map(e => e.textContent.trim())")
    check('Topology sections' not in head and 'Topology prototypes' in head, '%s: the column "Topology sections" is gone, "Topology prototypes" stays' % name, head)
    cell = js("""(() => { const i = Array.from(document.querySelectorAll('table thead th')).findIndex(e => e.textContent.trim() === 'Topology prototypes');
        const row = Array.from(document.querySelectorAll('table tbody tr')).find(r => r.textContent.includes('Page topology rule')); if (!row || i < 0) { return null; }
        const td = row.children[i], a = td.querySelector('a');
        return {text: td.textContent.trim(), link: a ? a.textContent.trim() : null, href: a ? a.getAttribute('href') : null}; })()""")
    check(cell is not None and cell['link'] == 'Topology prototypes' and cell['text'].replace('\u00a0', '') == 'Topology prototypes1' and 'topologyprototype.list' in cell['href'] and ruleid in cell['href'],
          '%s: the link "Topology prototypes" with the count 1 (one prototype per rule)' % name, cell)
    check(js("document.body.innerText.includes('Port, Neighbor') || document.body.innerText.includes('Device, Port')") is False, '%s: the sections are not named in the list' % name)
    shot(ws, js, name)
    chrome.close()
    api('topologyprototype.delete', [p['topology_prototypeid'] for p in stored(ruleid)])


def lld(hostid, key, value, wait_for):
    """A value of a trapper discovery rule, sent until LLD made what is waited for."""
    end = time.time() + 120
    while True:
        subprocess.run([SENDER, '-z', '127.0.0.1', '-p', '10051', '-s', PREFIX + ' L', '-k', key, '-o', value], capture_output=True, timeout=60)
        got = wait_for()
        if got:
            return got
        if time.time() > end:
            raise RuntimeError('LLD made nothing of ' + key)
        time.sleep(3)


def run(name, context, ruleid, cookie):
    action = 'topologyprototype.list&context=%s&parent_discoveryid=%s' % (context, ruleid)
    print('=== %s ===' % name)
    chrome, ws, js = P.open_page(cookie, 'tproto', 9300, action=action, ready=READY)
    js('window.confirm = () => true')
    check(js("%s !== null && %s.textContent.trim() === 'Create topology prototype'" % (BUTTON, BUTTON)), '%s: one button "Create topology prototype"' % name)
    check(js("!%s && !!(%s) && %s.classList.contains('selected') && %s.textContent.trim() === 'Topology prototypes'" % (LINE, TAB, TAB, TAB)),
          '%s: the tab "Topology prototypes" is selected, without a count; no line' % name, js("(%s) && (%s).textContent" % (TAB, TAB)))
    shot(ws, js, name + '_list_empty')

    click(js, '#js-create')
    wait(js, FORM, 'the window of a new prototype')
    check(tab_headers(js) == TABS and active(js) == 'Topology prototype', '%s: the tabs "Topology prototype", "Device", "Ports", "Neighbors", the first one open' % name, [tab_headers(js), active(js)])
    got = [label for label in shown(js) if label]
    check(got == ['Discovery rule', 'Device', 'Ports', 'Neighbors', 'Discover', 'Description'], '%s: the first tab has the rule, a box for each section and "Discover", nothing else' % name, got)
    state = js("[1, 2, 5].map(n => %s.querySelector('#section_' + n).checked)" % FORM)
    check(state == [True, True, True], '%s: a new prototype opens with the three sections on (LLD spec 2.35 section 2.6)' % name, state)
    holders = js("Array.from(%s.querySelectorAll('[name$=\"[name_template]\"], [name$=\"[key_template]\"]')).map(e => e.getAttribute('placeholder'))" % FORM)
    check(len(holders) == 6 and set(holders) == {'Default of the section'}, '%s: the placeholder of Observation name and Observation key is "Default of the section"' % name, holders)
    check(js("%s.querySelector('z-select[name=kind]') === null" % FORM), '%s: no Type' % name)
    shot(ws, js, name + '_form_create_first_tab')

    for section, title, key in BLOCKS:
        go(js, title)
        open_mapping(js, section)
        got = required(js)
        check(got == marks(section, *MARKS[key]), '%s, %s: the macros the row contract requires are marked (label asterisk, aria-required), with the hint of each group' % (name, title), got)
        labels = [label for label in shown(js) if label]      # the row of a hint has an empty label
        open_mapping(js, section)
        want = [x for x in OTHER[key] if x in ('Source', 'Source macro')] + TAIL + MARKS[key][0] + [x for x in OTHER[key] if x not in ('Source', 'Source macro')]
        check(labels == want, '%s, %s: the tab has the required macros first, the rest below in its order' % (name, title), labels)
        check(tab_off(js, section) == {'line': [], 'enabled': tab_off(js, section)['all'], 'all': tab_off(js, section)['all']}, '%s, %s: the section is on: no "This section is off.", the inputs can be changed' % (name, title), tab_off(js, section))
        shot(ws, js, '%s_form_create_tab_%s' % (name, key))
        if section == 2:
            hints(name, ws, js)

    go(js, 'Topology prototype')
    tick(js, 1)
    got = [label for label in shown(js) if label]
    check(got == ['Discovery rule', 'Device', 'Ports', 'Neighbors', 'Discover', 'Description'], '%s: the box of Ports off changes nothing else on the first tab' % name, got)
    shot(ws, js, name + '_form_create_first_tab_ports_off')
    go(js, 'Ports')
    got = tab_off(js, 1)
    check(got['line'] == ['This section is off.'] and got['enabled'] == 0 and got['all'] > 0, '%s: the tab of Ports that is off stays, its inputs are read only, it says "This section is off."' % name, got)
    open_mapping(js, 1)
    check([label for label in shown(js) if label] == TAIL + MARKS['port'][0] + OTHER['port'], '%s: the fields of the tab that is off are still shown' % name, shown(js))
    shot(ws, js, name + '_form_create_tab_ports_off')
    other = [tab_off(js, 5), tab_off(js, 2)]
    check(all(o['line'] == [] and o['enabled'] == o['all'] for o in other), '%s: the other two tabs stay on' % name, other)
    go(js, 'Topology prototype')
    tick(js, 1)
    go(js, 'Ports')
    got = tab_off(js, 1)
    check(got['line'] == [] and got['enabled'] == got['all'], '%s: the box on again turns the tab on' % name, got)

    go(js, 'Topology prototype')
    for section in (1, 2, 5):
        tick(js, section)
    got = [label for label in shown(js) if label]
    check(got == ['Discovery rule', 'Device', 'Ports', 'Neighbors', 'Discover', 'Description'], '%s: with the three boxes off the first tab is the same' % name, got)
    shot(ws, js, name + '_form_create_empty')
    go(js, 'Neighbors')
    click(js, '.overlay-dialogue .js-submit')
    wait(js, "document.querySelector('.overlay-dialogue .msg-bad')", 'the refusal of a prototype without a section')
    check(stored(ruleid) == [], '%s: a save without a section is refused' % name, js("document.querySelector('.overlay-dialogue .msg-bad').textContent"))
    check(active(js) == 'Topology prototype', '%s: no section at all: the first tab opens' % name, active(js))

    # a failed save opens the tab of the field: a key template that is too long (the input refuses it, a script does not) on Neighbors, then on Ports
    tick(js, 1)
    tick(js, 2)
    for section, title in ((2, 'Neighbors'), (1, 'Ports')):
        js("%s.querySelector('[name=\"sections[%d][key_template]\"]').value = 'x'.repeat(300)" % (FORM, section))
        go(js, 'Topology prototype')
        js("(() => { for (const m of document.querySelectorAll('.overlay-dialogue .msg-bad')) { m.remove(); } })()")
        click(js, '.overlay-dialogue .js-submit')
        wait(js, "document.querySelector('.overlay-dialogue .msg-bad')", 'the refusal of a key template that is too long')
        check(active(js) == title and stored(ruleid) == [], '%s: the failed save opens the tab of the failing field (%s)' % (name, title), [active(js), js("document.querySelector('.overlay-dialogue .msg-bad').textContent")])
        shot(ws, js, '%s_form_failed_save_%s' % (name, title.lower()))
        js("%s.querySelector('[name=\"sections[%d][key_template]\"]').value = ''" % (FORM, section))
    tick(js, 2)

    js("%s.querySelector('[name=\"sections[1][name_template]\"]').value = 'port {#IFNAME}'" % FORM)
    check(js("(() => { const d = %s.querySelector('textarea[name=description]'); return d !== null && d.value === '' && !d.readOnly && d.getAttribute('maxlength') === '65535'; })()" % FORM),
          '%s: Description (D127): a multiline box under Discover, empty on a new prototype, can be changed' % name)
    js("%s.querySelector('textarea[name=description]').value = %s" % (FORM, json.dumps(DESCRIPTION)))
    reloaded(js, lambda: click(js, '.overlay-dialogue .js-submit'), ROWS + ' === 1', 'the list with the new prototype')
    got = sections_of(stored(ruleid))
    check(list(got) == [1] and got[1]['name_template'] == 'port {#IFNAME}' and got[1]['fields'] == [], '%s: saved with the section Port only (its required macro empty: no refusal), without the inputs of the sections that are off' % name, got)
    check(js("%s === null && %s && %s.textContent.includes('1')" % (BUTTON, LINE, TAB)), '%s: no button, the line of one prototype per rule, the count on the tab' % name)
    check(js("document.querySelector('.msg-good') !== null"), '%s: the success message' % name)
    check(api('topologyprototype.get', {'discoveryids': [ruleid], 'output': ['description']})[0]['description'].replace('\r\n', '\n') == DESCRIPTION, '%s: the description is stored as typed (lines, UTF-8; the browser sends a line break as CRLF)' % name,
          api('topologyprototype.get', {'discoveryids': [ruleid], 'output': ['description']}))
    shot(ws, js, name + '_list_with_prototype')

    js('window.confirm = () => true')
    click(js, 'form[name=topology_prototype] tbody a')
    wait(js, FORM, 'the window of the prototype from its name')
    state = js("[1, 2, 5].map(n => %s.querySelector('#section_' + n).checked)" % FORM)
    check(state == [True, False, False], '%s: the box of the stored section is on' % name, state)
    got = js("%s.querySelector('textarea[name=description]').value" % FORM)
    check(got.replace('\r\n', '\n') == DESCRIPTION, '%s: the window opened again shows the saved description (save and reopen keep the text)' % name, got)
    shot(ws, js, name + '_form_edit_description')
    js("%s.querySelector('textarea[name=description]').value = %s" % (FORM, json.dumps(DESCRIPTION + ' (changed)')))
    go(js, 'Ports')
    open_mapping(js, 1)
    got = required(js)
    check(got == marks(1, *MARKS['port']), '%s: the edit form marks the macro of Port' % name, got)
    shot(ws, js, name + '_form_edit')
    js("%s.querySelector('[name=\"sections[1][name_template]\"]').value = ''; %s.querySelector('[name=\"sections[1][field][{#IFNAME}]\"]').value = '{#X}'" % (FORM, FORM))
    tick(js, 2)
    tick(js, 5)
    click(js, '.overlay-dialogue [name=discover]')      # untick "Discover"
    reloaded(js, lambda: click(js, '.overlay-dialogue .js-submit'), ROWS + ' === 1', 'the list after Update')
    got = sections_of(stored(ruleid))
    check(sorted(got) == [1, 2, 5] and got[1]['fields'] == [{'name': '{#IFNAME}', 'value': '{#X}'}] and got[1]['name_template'] == '', '%s: Update stores the change and the two new sections' % name, got)
    cell = js("document.querySelector('form[name=topology_prototype] tbody a').textContent")
    check(cell == 'Device, Port, Neighbor', '%s: the list shows the sections' % name, cell)
    shot(ws, js, name + '_list_three_sections')
    message = js("(document.querySelector('.msg-good') || {}).textContent || ''")
    check(message != '' and 'Undefined' not in message, '%s: the message of Update carries no PHP warning' % name, message)
    off = api('topologyprototype.get', {'discoveryids': [ruleid], 'output': ['discover']})[0]['discover']
    check(off == '1', '%s: "Discover" unticked is stored' % name, off)
    got = api('topologyprototype.get', {'discoveryids': [ruleid], 'output': ['description']})[0]['description']
    check(got.replace('\r\n', '\n') == DESCRIPTION + ' (changed)', '%s: Update stores the changed description' % name, got)

    click(js, 'form[name=topology_prototype] tbody a')
    wait(js, FORM, 'the window of the three sections')
    shot(ws, js, name + '_form_three_sections')
    # task 228 (D132): the field mapping is folded; Change opens the table; marks, Not used, Reset to defaults
    go(js, 'Ports')
    check(summary(js, 1) == 'Field mapping: 1 field changed' and table_shown(js, 1), '%s: a section with a difference opens its table at once, the line counts it' % name, [summary(js, 1), table_shown(js, 1)])
    go(js, 'Device')
    check(summary(js, 5) == 'Field mapping: default macros of the section' and not table_shown(js, 5), '%s: a section without a difference is folded: "default macros of the section"' % name, [summary(js, 5), table_shown(js, 5)])
    shot(ws, js, name + '_form_mapping_folded')
    click(js, '.overlay-dialogue #topology-section-tab-5 .js-mapping-toggle')
    check(table_shown(js, 5), '%s: Change opens the table of all fields' % name)
    click(js, '.overlay-dialogue #topology-section-tab-5 .js-mapping-toggle')
    check(not table_shown(js, 5), '%s: Change again folds it' % name)
    go(js, 'Ports')
    check(js("%s.querySelector('[name=\"sections[1][unused][{#IFINDEX}]\"]') === null && %s.querySelector('[name=\"sections[1][unused][{#IFDESCR}]\"]') !== null" % (FORM, FORM)),
          '%s: "Not used" is offered for every field but Port {#IFINDEX}' % name)
    set_input(js, 1, '{#IFSPEED}', '{#MYSPEED}')
    click_unused(js, 1, '{#IFDESCR}')
    check(summary(js, 1) == 'Field mapping: 3 fields changed', '%s: the line counts a typed field and a Not used one' % name, summary(js, 1))
    check(js("%s.querySelectorAll('#topology-section-tab-1 .js-mapping-mark:not(.display-none)').length" % FORM) == 3, '%s: a mark on each changed field' % name)
    check(js("%s.querySelector('[name=\"sections[1][field][{#IFDESCR}]\"]').disabled" % FORM), '%s: Not used disables the input of the field' % name)
    shot(ws, js, name + '_form_mapping_changed')
    click(js, '.overlay-dialogue #topology-section-tab-1 .js-mapping-reset')
    check(summary(js, 1) == 'Field mapping: default macros of the section' and js("Array.from(%s.querySelectorAll('#topology-section-tab-1 .js-mapping-input')).every(i => i.value === '' && !i.disabled)" % FORM),
          '%s: Reset to defaults empties the table' % name, summary(js, 1))
    set_input(js, 1, '{#IFNAME}', '{#X}')
    click_unused(js, 1, '{#IFDESCR}')
    reloaded(js, lambda: click(js, '.overlay-dialogue .js-submit'), ROWS + ' === 1', 'the list after the mapping change')
    got = sections_of(stored(ruleid))
    check(sorted((f['name'], f['value']) for f in got[1]['fields']) == [('{#IFDESCR}', ''), ('{#IFNAME}', '{#X}')], '%s: a typed field and Not used are stored (\'\' for not used)' % name, got[1]['fields'])
    click(js, 'form[name=topology_prototype] tbody a')
    wait(js, FORM, 'the window with the mapping')
    go(js, 'Ports')
    check(summary(js, 1) == 'Field mapping: 2 fields changed' and table_shown(js, 1) and js("%s.querySelector('[name=\"sections[1][unused][{#IFDESCR}]\"]').checked" % FORM),
          '%s: after the save the line counts the changes, the table is open at once, Not used is ticked' % name, summary(js, 1))
    click(js, '.overlay-dialogue #topology-section-tab-1 .js-mapping-reset')
    reloaded(js, lambda: click(js, '.overlay-dialogue .js-submit'), ROWS + ' === 1', 'the list after Reset')
    check(sections_of(stored(ruleid))[1]['fields'] == [], '%s: Reset and Update leave no field stored' % name)
    click(js, 'form[name=topology_prototype] tbody a')
    wait(js, FORM, 'the window of the three sections again')

    tick(js, 2)
    reloaded(js, lambda: click(js, '.overlay-dialogue .js-submit'), ROWS + ' === 1', 'the list after Update without Neighbors')
    check(sorted(sections_of(stored(ruleid))) == [1, 5], '%s: the box off removes the section' % name, stored(ruleid))

    js('window.confirm = () => true')
    click(js, 'form[name=topology_prototype] tbody a')
    wait(js, FORM, 'the window again')
    reloaded(js, lambda: click(js, '.overlay-dialogue .js-delete'), ROWS + ' === 0 && ' + BUTTON + ' !== null', 'the list after Delete in the window')
    check(stored(ruleid) == [], '%s: Delete in the window deletes, the list is read again' % name)

    api('topologyprototype.create', [{'itemid': ruleid, 'sections': [{'section': 2}]}])
    reloaded(js, lambda: js('location.reload()'), ROWS + ' === 1', 'the list with a prototype of the API')
    js('window.confirm = () => true')
    click(js, 'form[name=topology_prototype] tbody input[type=checkbox]')
    reloaded(js, lambda: click(js, '.js-massdelete'), ROWS + ' === 0', 'the list after Delete of the list')
    check(stored(ruleid) == [], '%s: Delete of the list deletes' % name)
    chrome.close()


cleanup()
try:
    cookie = P.login()
    tgroup = api('templategroup.create', {'name': PREFIX})['groupids'][0]
    hgroup = api('hostgroup.create', {'name': PREFIX})['groupids'][0]
    template = api('template.create', {'host': PREFIX + ' T', 'groups': [{'groupid': tgroup}]})['templateids'][0]
    host = api('host.create', {'host': PREFIX + ' H', 'groups': [{'groupid': hgroup}]})['hostids'][0]
    rules = {}
    for context, hostid in (('template', template), ('host', host)):
        ruleid = api('discoveryrule.create', {'hostid': hostid, 'name': 'Page topology rule', 'key_': 'page.tp.%s' % context, 'type': 2, 'lifetime_type': 1,
                                              'enabled_lifetime_type': 1})['itemids'][0]
        rules[context] = ruleid
        run(context, context, ruleid, cookie)
        rule_list(context, hostid, ruleid, cookie)

    # D118 item 10: a discovery rule prototype, on a template and on a host, and one below another (nested LLD)
    for context, hostid in (('template', template), ('host', host)):
        proto = api('discoveryruleprototype.create', {'hostid': hostid, 'ruleid': rules[context], 'name': 'Page topology inner {#X}', 'key_': 'page.tp.in.%s[{#X}]' % context, 'type': 2})['itemids'][0]
        run(context + '_prototype', context, proto, cookie)
        deep = api('discoveryruleprototype.create', {'hostid': hostid, 'ruleid': proto, 'name': 'Page topology deep {#Y}', 'key_': 'page.tp.deep.%s[{#X},{#Y}]' % context, 'type': 2})['itemids'][0]
        run(context + '_nested', context, deep, cookie)

    # a discovered rule prototype: LLD of a rule makes a rule of the rule prototype below it, with the prototype below that
    lhost = api('host.create', {'host': PREFIX + ' L', 'groups': [{'groupid': hgroup}]})['hostids'][0]
    outer = api('discoveryrule.create', {'hostid': lhost, 'name': 'Page topology outer', 'key_': 'page.tp.outer', 'type': 2})['itemids'][0]
    inner = api('discoveryruleprototype.create', {'hostid': lhost, 'ruleid': outer, 'name': 'Page topology inner {#X}', 'key_': 'page.tp.inner[{#X}]', 'type': 2})['itemids'][0]
    deep = api('discoveryruleprototype.create', {'hostid': lhost, 'ruleid': inner, 'name': 'Page topology deep {#Y}', 'key_': 'page.tp.deep[{#X},{#Y}]', 'type': 2})['itemids'][0]
    api('topologyprototype.create', [{'itemid': deep, 'sections': [{'section': 2}]}])

    def made():
        got = api('discoveryruleprototype.get', {'hostids': [lhost], 'output': ['itemid', 'key_', 'flags']})
        ids = [r['itemid'] for r in got if r['key_'] == 'page.tp.deep[a,{#Y}]']
        return ids[0] if ids and api('topologyprototype.get', {'discoveryids': ids, 'output': []}) else None

    discovered('host_discovered_prototype', 'host', lld(lhost, 'page.tp.outer', json.dumps([{'{#X}': 'a'}]), made), cookie)

    api('topologyprototype.create', [{'itemid': rules['template'], 'description': DESCRIPTION, 'sections': [{'section': 1}]}])
    linked = api('host.create', {'host': PREFIX + ' I', 'groups': [{'groupid': hgroup}], 'templates': [{'templateid': template}]})['hostids'][0]
    inherited(api('discoveryrule.get', {'hostids': [linked], 'filter': {'key_': 'page.tp.template'}, 'output': ['itemid']})[0]['itemid'], cookie)
finally:
    cleanup()
print('All checks passed' if not failed else '%d check(s) FAILED' % failed)
sys.exit(1 if failed else 0)
