#!/usr/bin/env python3
"""task 189 part 4 (UI spec 0.8 §12.10 items 13 and 14; FR-D O-2, O-11): the pair panel and the decision cards, 1500 x 900, no write to the database (the pair is stubbed in the page).
  - the pair panel: header "A and B" with the reason, "Candidates (2)" side by side with a radio Keep in each column, "Merge into <kept>" that follows the radio, "Not the same device", the consequence under the buttons;
  - no browser confirm for Merge (the panel shows the consequence);
  (the decision cards of a manual link are read by contradiction_click_check)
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
chrome, ws, js = P.open_page(cookie, 'dp', 9761)
P.idle(js)
js("""(() => { const a = {id: 9001, name: 'SW-A', chassis_id: 'aa:bb:cc:00:00:01', mgmt_ip: '10.9.9.1', represented: null, created_at: 100}, b = {id: 9002, name: 'SW-B', chassis_id: null, mgmt_ip: '10.9.9.1', represented: null, created_at: 200};
    view.nodes.set('9001', a); view.nodes.set('9002', b); view.selectPair(a, {device_id: 9002, name: 'SW-B', reason: 'same_address', value: '10.9.9.1'}); return true; })()""")
r = js("""(() => { const d = document.getElementById('topology-details'); return {title: (d.querySelector('.topology-node-title') || {textContent: ''}).textContent, sub: (d.querySelector('.topology-node-summary') || {textContent: ''}).textContent,
    summary: (d.querySelector('summary') || {textContent: ''}).textContent, radios: d.querySelectorAll('.topology-pair-keep').length, checked: (d.querySelector('.topology-pair-keep:checked') || {value: null}).value,
    merge: (d.querySelector('.topology-pair-merge') || {textContent: ''}).textContent, bold: Array.from(d.querySelectorAll('td strong')).map(e => e.textContent), cons: (d.querySelector('.topology-pair-consequence') || {textContent: ''}).textContent}; })()""")
check('SW-A' in r['title'] and 'SW-B' in r['title'] and 'same address' in r['sub'], 'the header names the pair and the reason', r)
check(r['summary'].startswith('Candidates') and r['radios'] == 2 and r['checked'] == '9001', 'Candidates (2) with a Keep radio per column; the older Device is proposed', r)
check(r['merge'] == 'Merge into SW-A' and r['bold'] == ['10.9.9.1', '10.9.9.1'], 'the button names the kept Device; the matched value is bold', r)
check('SW-B is deleted' in r['cons'] and 'Not the same device' in r['cons'], 'the consequence is under the buttons', r['cons'])
js("(() => { const r = document.querySelectorAll('.topology-pair-keep')[1]; r.checked = true; r.dispatchEvent(new Event('change', {bubbles: true})); return true; })()")
r = js("(() => { const m = document.querySelector('.topology-pair-merge'); return {t: m.textContent, keep: m.dataset.keep, remove: m.dataset.remove}; })()")
check(r == {'t': 'Merge into SW-B', 'keep': '9002', 'remove': '9001'}, 'the radio changes the button and the ids', r)
chrome.close()
print('\n%s' % ('%d check(s) FAILED' % failed if failed else 'All decision panel checks passed.'))
sys.exit(1 if failed else 0)
