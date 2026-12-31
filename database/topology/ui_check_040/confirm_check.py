#!/usr/bin/env python3
"""task 189 part 3 (UI spec 0.8 §12.10 item 11; sheet 13; FR-D O-2, O-6, O-13): the four confirmation dialogs, 1500 x 900, R1 data. Nothing is written: the requests that change data are replaced by a counter.
  - Delete a discovered link: the title names the link, the text says "It comes back if <A> or <B> reports it again.", the buttons Delete link and Cancel;
  - Delete a manual link: "Discovery may add its own link on this port at the next run.";
  - Delete Device: the consequences of FR-D O-13 (a manual Device: its ports and its manual links);
  - Remove the association: "<device> is no longer shown as <host>. Its links stay.";
  - Cancel and Escape send nothing; the primary button sends the request once.
Exit code 1 when a check fails."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import page_shot as P

if not os.environ.get('ZBX_UI_USER') or not os.environ.get('ZBX_UI_PASSWORD'):
    print('ZBX_UI_USER and ZBX_UI_PASSWORD are needed')
    sys.exit(2)
failed = 0


def check(condition, text, detail=None):
    global failed
    print(('  ok: ' if condition else '  FAIL: ') + text + ('' if condition else ' ' + json.dumps(detail)))
    failed += 0 if condition else 1


cookie = P.login()
P.quiet_run_row()
chrome, ws, js = P.open_page(cookie, 'cf', 9770)
P.idle(js)
# the requests that change data are counted and answered with an empty object; the reads go on
js("""window.__writes = []; (() => { const original = view.request.bind(view); view.request = (action, ...rest) => {
    if (action === 'topology.devices.delete' && JSON.parse(rest[0]?.body ?? '{}').preview) { return Promise.resolve({manual_links: 2}); }      // D162: the read before the confirmation, nothing is deleted
    if (/^topology\\.(ports\\.unlink|link\\.remove|devices\\.delete|depromote)/.test(String(action))) { window.__writes.push(String(action)); return Promise.resolve({}); }
    return original(action, ...rest); }; })()""")
writes = lambda: js('window.__writes.length')

print('=== Delete a discovered link ===')
js("""(() => { const l = view.links.find(l => l.type === 'link' && l.target_port_id && l.discovered_via !== 'manual' && l.source_port_id && l.target_port_id); window.__link = view.resolvedLink(l); view.guard(() => view.deleteLink(window.__link)); })()""")
info = P.confirm_dialog(js, press=None)
names = js("[window.__link.source.label ?? window.__link.source.name, window.__link.target.label ?? window.__link.target.name, window.__link.source_port, window.__link.target_port]")
check(info['title'] == 'Delete the link %s %s ↔ %s %s?' % (names[0], names[2], names[1], names[3]), 'the title names the link and both ports', info)
check(info['text'] == 'It comes back if %s or %s reports it again.' % (names[0], names[1]), 'the text: the consequence (FR-D O-2)', info)
check(info['buttons'] == ['Delete link', 'Cancel'], 'the primary button repeats the action: "Delete link", then Cancel', info)
js("document.querySelector('.overlay-dialogue.topology-confirm .overlay-dialogue-footer .btn-alt').click()")
P.until(js, "!document.querySelector('.overlay-dialogue.topology-confirm')", 'closed')
check(writes() == 0, 'Cancel sends nothing', writes())
js("void view.guard(() => view.deleteLink(window.__link))")
P.confirm_dialog(js, press=None)
ws.call('Input.dispatchKeyEvent', type='keyDown', key='Escape', code='Escape', windowsVirtualKeyCode=27)
ws.call('Input.dispatchKeyEvent', type='keyUp', key='Escape', code='Escape', windowsVirtualKeyCode=27)
P.until(js, "!document.querySelector('.overlay-dialogue.topology-confirm')", 'closed by Escape')
check(writes() == 0, 'Escape sends nothing', writes())
js("void view.guard(() => view.deleteLink(window.__link))")
P.confirm_dialog(js, press='primary')
P.idle(js)
check(js('window.__writes') == ['topology.ports.unlink'], 'the primary button sends the request once', js('window.__writes'))
check(js("Array.from(document.querySelectorAll('.msg-good')).some(e => e.textContent.includes('Link deleted'))"), 'and the success message "Link deleted" shows')

print('=== Delete a manual link ===')
js("""window.__writes = []; void view.guard(() => view.deleteLink({type: 'link', discovered_via: 'manual', source: {label: 'Router1'}, target: {label: 'UPS1'}, source_port: 'Gi0/1', target_port: null, source_port_id: '1', target_port_id: '2', edge_id: '9'}))""")
info = P.confirm_dialog(js, press='cancel')
check(info['title'] == 'Delete the manual link Router1 Gi0/1 ↔ UPS1?' and info['text'] == 'Discovery may add its own link on this port at the next run.' and info['buttons'] == ['Delete link', 'Cancel'], 'a manual link: the title and the consequence', info)

print('=== Delete Device ===')
js("""(() => { const d = Array.from(view.nodes.values()).find(n => n.type === 'device' && !n.represented && !n.manual && String(n.label).startsWith('FortiAP')); window.__device = d; void view.guard(() => view.duplicateAction('delete', {device: d.id})); })()""")
info = P.confirm_dialog(js, press='cancel')
label = js("window.__device.label ?? window.__device.name")
check(info['title'] == 'Delete %s?' % label and info['text'].startswith('Its ports and discovered links are deleted.') and 'decisions are deleted too' in info['text'] and info['text'].endswith('Zabbix creates a new Device.') and info['buttons'] == ['Delete device', 'Cancel'],
      'Delete Device: the title names the Device, the text the consequences of FR-D O-13', info)
js("""(() => { window.__device.manual = true; void view.guard(() => view.duplicateAction('delete', {device: window.__device.id})); })()""")
info = P.confirm_dialog(js, press='cancel')
check(info['text'] == 'Its ports are deleted too. Manual links deleted with it: 2.', 'a manual Device: its ports and the number of its manual links (D162)', info)
js("window.__device.manual = false")
check(writes() == 0, 'Cancel sends nothing', writes())

print('=== Remove the association ===')
js("""(() => { const host = Array.from(view.nodes.values()).find(n => n.type === 'host' && n.device && n.device.represented); window.__host = host;
    window.__item = view.nodeMenuItems(host).find(i => i.label === 'Remove association'); })()""")
check(js("!!window.__item"), 'the menu of a Host with a Device has "Remove association"')
js("void window.__item.clickCallback()")
info = P.confirm_dialog(js, press=None)
host = js("window.__host.label ?? window.__host.name"); device = js("window.__host.device.label ?? window.__host.device.name")
check(info['title'] == 'Remove the association of %s?' % device and info['text'] == '%s is no longer shown as %s. Its links stay.' % (device, host) and info['buttons'] == ['Remove association', 'Cancel'], 'the title names the Device, the text says what changes (FR-D O-6)', [info, device, host])
js("document.querySelector('.overlay-dialogue.topology-confirm .overlay-dialogue-footer .btn-alt').click()")
P.until(js, "!document.querySelector('.overlay-dialogue.topology-confirm')", 'closed')
check(writes() == 0, 'Cancel sends nothing', writes())
chrome.close()
print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'All confirmation checks passed.'))
sys.exit(1 if failed else 0)
