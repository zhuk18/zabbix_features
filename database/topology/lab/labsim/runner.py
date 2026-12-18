"""Scenario runner (topology-4-lab-simulator.md "Scenario runner"): per step switch data -> poll -> wait -> ingest -> assert -> report."""
import contextlib
import functools
import inspect
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

from . import ctl, db, gen, zbx
from .model import HERE, LabError, OPERATOR_ACTIONS, operator_actions

SCHEDULE_FILE = os.path.join(ctl.RUN_DIR, 'schedule.json')
FRESH_FILE = os.path.join(ctl.RUN_DIR, 'freshness.json')
SOURCES_FILE = os.path.join(ctl.RUN_DIR, 'sources.json')
STOP_FILE = os.path.join(ctl.RUN_DIR, 'runs_stopped.json')      # the value of automatic_runs_stopped before the run that stopped the automatic runs
STOP_POLL = 0.1                  # seconds between two writes of the stop while a run of the runner is waited for
DERIVED = os.path.join(HERE, 'php', 'derived.php')
LAST_INGEST = {}      # the record of the last run_ingest of this process (`labsim show` prints it)


def server_running():
    return subprocess.run(['pgrep', '-x', 'zabbix_server'], capture_output=True).returncode == 0


_stop_held = 0      # the blocks of automatic_runs_stopped that are open in this process


def runs_stop_holder():
    """The process id of another living process that holds the stop (STOP_FILE), else None. A block of this process counts as this process."""
    try:
        with open(STOP_FILE) as f:
            pid = json.load(f).get('pid')
    except FileNotFoundError:
        return None
    if pid == os.getpid():
        return pid if _stop_held else None
    return pid if pid and ctl.alive(pid) else None


def restore_runs_stopped(conn, log=print):
    """Puts back the value of `automatic_runs_stopped` that STOP_FILE keeps and removes the file; the file is there while a `run` or `show` holds the stop, and stays when one is killed.
    Returns the value put back, None when there was nothing to do. A crash that the server recorded meanwhile keeps its own stop (topology-12 §7.1 item 4: a user ends it)."""
    if not os.path.exists(STOP_FILE) or runs_stop_holder() is not None:      # a living holder puts its value back itself
        return None
    with open(STOP_FILE) as f:
        saved = json.load(f)['automatic_runs_stopped']
    if db.crash_marked(conn):
        log('note: the server recorded a crashed run; the automatic runs stay stopped until a user requests a run')
        saved = None
    else:
        db.set_runs_stopped(conn, saved)
    os.remove(STOP_FILE)
    return saved


def _interrupt(signum, frame):
    raise KeyboardInterrupt


@contextlib.contextmanager
def automatic_runs_stopped(conn, log=print):
    """Lab spec 8.2 "No other run in a scenario run" (D108): the automatic runs of the server are stopped while the block runs, and the value that was there is put back at its end, also after a
    failure, SIGINT or SIGTERM. The end of a run that a user requested ends the stop (topology-12 §7.1 item 4), so every run of the runner inside the block sets it again (run_ingest).
    A block inside another one (this process, or a `labsim` child of a lab tool that holds the stop) only sets the stop: the outer block puts the value back."""
    global _stop_held
    if runs_stop_holder() is not None:
        db.set_runs_stopped(conn, 1)
        yield
        return
    restore_runs_stopped(conn, log)          # what a killed earlier run left
    saved = db.runs_stopped(conn)
    if saved is None:                        # no run row: no run was ever requested, there is nothing to stop yet
        yield
        return
    os.makedirs(os.path.dirname(STOP_FILE), exist_ok=True)
    with open(STOP_FILE, 'w') as f:
        json.dump({'automatic_runs_stopped': saved, 'pid': os.getpid()}, f)
    _stop_held += 1
    signals = (signal.SIGINT, signal.SIGTERM) if threading.current_thread() is threading.main_thread() else ()
    handlers = {s: signal.getsignal(s) for s in signals}
    try:
        if signals:
            signal.signal(signal.SIGTERM, _interrupt)
        db.set_runs_stopped(conn, 1)
        yield
    finally:
        for s in signals:
            signal.signal(s, signal.SIG_IGN)          # a second Ctrl-C must not leave the stop set
        _stop_held -= 1
        try:
            restore_runs_stopped(conn, log)
        finally:
            for s, handler in handlers.items():
                signal.signal(s, handler)


def _with_runs_stopped(run_scenario):
    """`run` with the automatic runs of the server stopped from its start to its end (automatic_runs_stopped)."""
    @functools.wraps(run_scenario)
    def wrapper(*args, **kwargs):
        given = inspect.signature(run_scenario).bind(*args, **kwargs)
        given.apply_defaults()
        with automatic_runs_stopped(given.arguments['conn'], given.arguments['log']):
            return run_scenario(*args, **kwargs)
    return wrapper


def run_ingest(settings, timeout=3600, keep_stopped=False):
    """One run of the server (task 215, D109: the C run is the only executor; the name stays from the PHP ingest that it replaced). It is requested through the API as a user
    request (`topologyrun.request`, reason `user`) and waited for. A user request is taken also while the automatic runs are stopped (topology-12 §7.1 item 4: the stop keeps out
    every reason but `user`, the check is in the take of the manager). The manager must run (`StartTopologyManagers` >= 1): without it the request stays and this fails after the
    wait. A run of the server itself that is active (its own `data` request) is waited for first; the run that ends after the request, was started by a user request and is not the run that was there before is ours.
    Returns the record that the callers read, as the status file of the PHP run had it: `status` (`done`), `started_at`, `finished_at`, `summary`, `run_id`, `error`.
    `keep_stopped` (inside automatic_runs_stopped): the stop is written again every STOP_POLL while the run is waited for. The end of this run clears it, and the manager sleeps at least 1 s
    after a run before it takes the next request, so no automatic run (an hourly `timer` request that came during this run) starts before the stop is back."""
    api = zbx.Api(settings['zabbix']['url'])
    conn = db.connect(settings)

    def hold():
        if keep_stopped:
            db.set_runs_stopped(conn, 1)

    def pause(seconds):
        if not keep_stopped:
            time.sleep(seconds)
            return
        end = time.time() + seconds
        while True:
            hold()
            if time.time() >= end:
                return
            time.sleep(STOP_POLL)

    try:
        for _ in range(600):
            before = api.call('topologyrun.get', {'output': 'extend'})
            if before['status'] != '2':
                break
            pause(2)      # a run of the server itself that is running is over first; a request that waits (status 1, an automatic `data` request that the stop keeps waiting) is not waited for: ours replaces it
        else:
            raise LabError('a topology request or run stays active (is the server started with StartTopologyManagers=1?)')
        start = int(time.time())
        api.call('topologyrun.request', {})
        deadline = time.time() + timeout
        while time.time() < deadline:
            hold()
            state = api.call('topologyrun.get', {'output': 'extend', 'selectSummary': 'extend'})
            # status 1: a request that came after our run was taken waits (the API reports it instead of done or error); it is a `data` request of the server, which the stop keeps waiting
            if state['status'] in ('1', '3', '4', '5') and int(state['finished_at']) >= start and state.get('started_reason') == 'user' and state['started_at'] != before['started_at']:
                hold()
                if state['status'] in ('4', '5') or (state['status'] == '1' and state.get('error')):
                    raise LabError('the run ended with status %s: %s' % (state['status'], (state.get('error') or '')[:500]))
                row = db.run_row(conn) or {}
                LAST_INGEST.clear()
                LAST_INGEST.update({'status': 'done', 'started_at': int(state['started_at']), 'finished_at': int(state['finished_at']), 'summary': state.get('summary') or {},
                        'run_id': row.get('run_id'), 'error': state.get('error', ''), 'started_by': state.get('started_by'), 'started_reason': state.get('started_reason')})
                return dict(LAST_INGEST)
            pause(1)
        raise LabError('the run did not finish in %s s (is the server started with StartTopologyManagers=1?)' % timeout)
    finally:
        conn.close()


def run_derived(port_items=False):
    """The derived state the UI reads (php/derived.php: read only), as a dict; LabError if the helper fails.
    port_items: also the items of every Port as the view finds them (model §3.2, 2.93): `port_items`, port id -> item ids."""
    p = subprocess.run(['php', DERIVED] + (['--port-items'] if port_items else []), capture_output=True, text=True, timeout=120)
    try:
        answer = json.loads(p.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        answer = {'error': (p.stderr or p.stdout).strip()[:300]}
    if p.returncode or 'error' in answer:
        raise LabError('the read-only helper failed: %s' % answer.get('error'))
    return answer


class Result:
    def __init__(self, kind, spec, status, message=''):
        self.kind, self.spec, self.status, self.message = kind, spec, status, message

    def as_dict(self):
        return {'assert': self.kind, 'spec': self.spec, 'result': self.status, 'message': self.message}


MAC_FORM = re.compile(r'^[0-9a-fA-F]{2}([:.-]?[0-9a-fA-F]{2}){5}$')


def normal_chassis(key):
    """A chassis id key in normal form (normalization §4.1, §4.2): a MAC in any text form becomes lower-case colon-separated hex; anything else stays as it is."""
    key = str(key)
    if MAC_FORM.match(key):
        digits = re.sub(r'[^0-9a-fA-F]', '', key).lower()
        return ':'.join(digits[i:i + 2] for i in range(0, 12, 2))
    return key


def split_end(ref):
    """An end of a link or an observation: `Device`, `Device:port` (split at the first ':') or {device: <key>, port: <name>}. A Device key is a text, or the explicit
    form {sysname: <value>} / {chassis: <value>}. Returns (Device key, port or None)."""
    if isinstance(ref, dict):
        bad = set(ref) - {'device', 'port'}
        if bad or 'device' not in ref:
            raise LabError('bad end %r: the object form is {device: <key>, port: <name>}' % (ref,))
        key = ref['device']
        return (key if isinstance(key, dict) else str(key)), (None if ref.get('port') is None else str(ref['port']))
    ref = str(ref)
    if ':' in ref:
        device, port = ref.split(':', 1)
        return device, port
    return ref, None


def resolve_device(state, key):
    """The Device node ids of a Device key (lab spec 8.3): the sysname; if no Device or several have that sysname, the chassis id in normal form. A key that gives
    several Devices fails with `ambiguous key <key>`. No Device at all is an empty list (a link to it is absent).
    The explicit key {sysname: <value>} or {chassis: <value>} compares only that attribute (the chassis in normal form); no Device is `no device <key>`, several
    are `ambiguous key <key>`."""
    nodes = state.get('device_nodes') or []
    if isinstance(key, dict):
        if len(key) != 1 or next(iter(key)) not in ('sysname', 'chassis'):
            raise LabError('bad Device key %r: the explicit forms are {sysname: <value>} and {chassis: <value>}' % (key,))
        kind, value = next(iter(key.items()))
        if kind == 'sysname':
            found = [n['id'] for n in nodes if n['sysname'] == str(value)]
        else:
            want = normal_chassis(value)
            found = [n['id'] for n in nodes if want in (n['chassis_id'], n['mac'])]
        if not found:
            raise LabError('no device %s' % (key,))
        if len(found) > 1:
            raise LabError('ambiguous key %s' % (key,))
        return found
    named = [n['id'] for n in nodes if n['sysname'] == key]
    if len(named) == 1:
        return named
    want = normal_chassis(key)
    by_chassis = [n['id'] for n in nodes if want in (n['chassis_id'], n['mac'])]
    found = by_chassis or named
    if len(found) > 1:
        raise LabError('ambiguous key %s' % key)
    return found


def device_ids(state, key):
    """The Device node ids that a key gives, for `device_count` and `candidate` (lab spec 8.3, 2.21): the same lookup as resolve_device, but several Devices are
    not an error: they are what is counted."""
    nodes = state.get('device_nodes') or []
    if isinstance(key, dict):
        kind, value = next(iter(key.items()))
        want = str(value) if kind == 'sysname' else normal_chassis(value)
        return [n['id'] for n in nodes if (n['sysname'] == want if kind == 'sysname' else want in (n['chassis_id'], n['mac']))]
    named = [n['id'] for n in nodes if n['sysname'] == key]
    if len(named) == 1:
        return named
    want = normal_chassis(key)
    return [n['id'] for n in nodes if want in (n['chassis_id'], n['mac'])] or named


def candidate_pairs(state, ids, reason):
    """The pairs among the Devices `ids` that have a duplicate candidate of this reason on each other (an unordered pair counts once)."""
    ids = set(ids)
    pairs = set()
    for n in state.get('device_nodes') or []:
        if n['id'] in ids:
            for c in n.get('candidates') or []:
                if c['device_id'] in ids and c['reason'] == reason:
                    pairs.add(frozenset((n['id'], c['device_id'])))
    return len(pairs)


def links_to_several(state, near, far, type_=None):
    """Lab spec 8.3 (2.22), "Several Devices at the far end of a link": the near end is `Device:port` (one Device, one port) and the far end is a key that gives several
    Devices. The links on the near port whose far Device is one of the Devices of the key (and, for `Device:port`, whose far port has that name). Returns None when the
    exception does not apply (the near end has no port or gives not one Device, or the far key gives one Device or none): the caller uses find_links, where an ambiguous
    key fails as before."""
    near_key, near_port = split_end(near)
    far_key, far_port = split_end(far)
    if near_port is None or isinstance(far_key, dict):          # an explicit key keeps its rule: several Devices fail (2.10)
        return None
    try:
        near_ids = resolve_device(state, near_key)
    except LabError:
        return None
    if len(near_ids) != 1:
        return None
    far_ids = set(device_ids(state, far_key))
    if len(far_ids) < 2:
        return None
    out = []
    for l in state['links']:
        if type_ and l['type'] != type_:
            continue
        for i in (0, 1):
            if l['end_devices'][i] == near_ids[0] and l['end_ports'][i] == near_port and l['end_devices'][1 - i] in far_ids \
                    and (far_port is None or l['end_ports'][1 - i] == far_port):
                out.append(l)
                break
    return out


def link_candidates(state, a, b, type_=None):
    """The links of a `link` assertion: the exception of lab spec 8.3 (2.22) first, else find_links (an ambiguous key fails)."""
    several = links_to_several(state, a, b, type_)
    return several if several is not None else find_links(state, a, b, type_)


def _end_matches(state, link, idx, ref, cache):
    key, port = split_end(ref)
    ck = (id(state), repr(key))
    if ck not in cache:
        cache[ck] = set(resolve_device(state, key))
    if link['end_devices'][idx] not in cache[ck]:
        return False
    return port is None or link['end_ports'][idx] == port


def find_links(state, a, b, type_=None):
    out = []
    cache = {}
    for l in state['links']:
        if type_ and l['type'] != type_:
            continue
        if (_end_matches(state, l, 0, a, cache) and _end_matches(state, l, 1, b, cache)) or \
                (_end_matches(state, l, 1, a, cache) and _end_matches(state, l, 0, b, cache)):
            out.append(l)
    return out


COUNTER_POLL_GAP = 30            # lab spec 9 S6 "Load reading": seconds between two polls of the counter items
COUNTER_PAIR_MAX = 60            # a value counts only when its clock is less than this after the previous value of the same item
COUNTER_POLLS = 3


def read_fresh_counters(api, conn, itemids, log=print, sleep=time.sleep, now=time.time):
    """Lab spec 9 S6 "Load reading": make Zabbix poll the counter items ("check now") 30 s apart and wait until every item has a value whose clock is less than
    60 s after the previous value of the same item (a 32-bit counter wraps in about 360 s at 95 % of 100 Mbit/s: a longer gap gives a wrong rate). At most 3 polls.
    Returns the number of polls; LabError('no fresh counter pair') when 3 polls did not give a pair for every item."""
    itemids = sorted({str(i) for i in itemids})
    start = int(now())
    for poll in range(1, COUNTER_POLLS + 1):
        t0 = now()
        before = {i: (db.item_history(conn, i, 1) or [(0, None)])[0][0] for i in itemids}
        zbx.check_now(api, itemids)
        while now() < t0 + COUNTER_POLL_GAP - 2 and any((db.item_history(conn, i, 1) or [(0, None)])[0][0] <= before[i] for i in itemids):
            sleep(1)
        fresh = True
        for i in itemids:
            h = db.item_history(conn, i, 2)
            if len(h) < 2 or h[0][0] < start or h[0][0] - h[1][0] >= COUNTER_PAIR_MAX:
                fresh = False
        if fresh:
            return poll
        if poll < COUNTER_POLLS:
            sleep(max(0, t0 + COUNTER_POLL_GAP - now()))
    raise LabError('no fresh counter pair')


CAUSE = ('superseded_by', 'superseded_run', 'superseded_reporter', 'superseded_user')      # model §4.2 2.159: the cause of the last replacement of a link


def evaluate(a, state, ingest, history, clocks_hist, step, derived=None):
    """One assertion. Returns Result. Forms: topology-4-lab-simulator.md "Assertions" plus snapshot_unchanged (an extension).

    derived: a zero-argument callable returning the helper's derived state (run_derived()), for stale, contradiction and badge.
    """
    if 'pending' in a:
        return Result('pending', a, 'pending', a['pending'])
    if 'link' in a:
        x, y = a['link']
        ls = link_candidates(state, x, y, a.get('type'))
        if a.get('discovered_via'):
            ls = [l for l in ls if l['discovered_via'] == a['discovered_via']]
        if a.get('far_port_reason'):
            ls = [l for l in ls if l['far_port_reason'] == a['far_port_reason']]
        if 'speed_mismatch' in a:      # task 120: both ends are up ports with known, different speeds (the page draws the warning mark)
            ls = [l for l in ls if l['speed_mismatch'] == bool(a['speed_mismatch'])]
        if 'ports_differ' in a:      # task 130 (lab 2.41, model §8.5): attrs.ports_differ of a port-level link (the LLDP and the CDP rows name different remote ports)
            ls = [l for l in ls if l['ports_differ'] == bool(a['ports_differ'])]
        want = a.get('state', 'active')
        if want == 'stale' or 'stale' in a:
            by_edge = {l['edge_id']: l for l in derived()['links']}
            ls = [dict(l, stale=by_edge.get(str(l['id']), {}).get('stale')) for l in ls]
        if want == 'stale':
            hit = [l for l in ls if l['state'] == 'active' and l['stale']]
            return Result('link', a, 'pass' if hit else 'fail',
                          '' if hit else 'no stale active link %s - %s (found: %s)' % (x, y, [(l['ends'], l['state'], l['stale']) for l in ls]))
        if 'stale' in a:
            ls = [l for l in ls if l['stale'] == a['stale']]
        if want == 'absent':
            active = [l for l in ls if l['state'] == 'active']
            return Result('link', a, 'fail' if active else 'pass',
                          'unexpected active link: %s' % [(l['ends'], l['type'], l['discovered_via']) for l in active] if active else '')
        ok = any(l['state'] == want for l in ls)
        return Result('link', a, 'pass' if ok else 'fail',
                      '' if ok else 'no %s link %s - %s (found: %s)' % (want, x, y, [(l['ends'], l['type'], l['discovered_via'], l['state']) for l in ls]))
    if 'observation_count' in a:
        r = a['observation_count']
        if 'edge' in r:
            ids = {l['id'] for l in find_links(state, r['edge'][0], r['edge'][1])}
            n = len([o for o in state['observations'] if o['outcome'] == r['outcome'] and o['edge_id'] in ids])
            where = 'of link %s - %s' % (r['edge'][0], r['edge'][1])
        else:
            n = len([o for o in state['observations'] if o['outcome'] == r['outcome']])      # task 183: no `edge` counts the observations of the whole run
            where = 'in the run'
        return Result('observation_count', a, 'pass' if n == r['equals'] else 'fail',
                      '' if n == r['equals'] else '%d %s observation(s) %s, expected %s' % (n, r['outcome'], where, r['equals']))
    if 'contradiction' in a:
        r = a['contradiction']
        ids = {str(l['id']) for l in find_links(state, r['link'][0], r['link'][1])}
        if not ids:
            return Result('contradiction', a, 'fail', 'no link %s - %s' % tuple(r['link']))
        entries = [c for c in derived()['contradictions'] if c['edge_id'] in ids and c['contradicted']]
        want = sorted(r.get('hidden_neighbors') or [])
        got = sorted({n for c in entries for n in c['hidden_neighbors']})
        ok = got == want and bool(entries) == bool(want)
        return Result('contradiction', a, 'pass' if ok else 'fail',
                      '' if ok else 'hidden neighbors %s, expected %s' % (got, want))
    if 'link_items' in a or 'link_load' in a or 'link_severity' in a:
        # the items, the load and the severity that the UI shows for a link (model §3.2, §4.8; php/derived.php): link_items {link} - both end ports have
        # items (the end ports have items that the view finds, model §3.2); link_load {link, percent, tolerance} - both sides within tolerance (default 5 points) of percent;
        # link_severity {link, present: bool} - the link has (or has not) a severity from an active trigger on the items of its end ports
        kind = 'link_items' if 'link_items' in a else 'link_load' if 'link_load' in a else 'link_severity'
        r = a[kind]
        ids = {str(l['id']) for l in find_links(state, r['link'][0], r['link'][1], 'physical_link')}
        mine = [l for l in derived()['links'] if l['edge_id'] in ids]
        if not mine:
            return Result(kind, a, 'fail', 'no link %s - %s' % tuple(r['link']))
        l = mine[0]
        if kind == 'link_items':
            ok = (l.get('items_local') or 0) > 0 and (l.get('items_remote') or 0) > 0
            return Result(kind, a, 'pass' if ok else 'fail', '' if ok else 'items at the ends: %s / %s' % (l.get('items_local'), l.get('items_remote')))
        if kind == 'link_load':
            got = [l.get('load_local'), l.get('load_remote')]
            tol = float(r.get('tolerance', 5))
            ok = all(g is not None and abs(g - float(r['percent'])) <= tol for g in got)
            return Result(kind, a, 'pass' if ok else 'fail', '' if ok else 'load %s %%, expected %s +- %s' % (got, r['percent'], tol))
        has = l.get('severity') is not None
        ok = has == bool(r.get('present', True))
        return Result(kind, a, 'pass' if ok else 'fail', '' if ok else 'severity %s, expected %s' % (l.get('severity'), 'present' if r.get('present', True) else 'none'))
    if 'junction' in a:
        # the Junction projection the UI draws (model 12.6; php/derived.php: CTopologyPrototype::getJunctions): on the Port `Device:port`, with exactly these Devices behind it (their labels:
        # the name, else the chassis id), or, with `present: false`, none on that Port
        r = a['junction']
        device, port = split_end(r['port'])
        found = [j for j in derived().get('junctions', []) if j['device'] == device and j['port'] in (port, gen.long_name(port))]
        want = sorted(str(x) for x in r.get('devices') or [])
        if not r.get('present', True):
            return Result('junction', a, 'pass' if not found else 'fail', '' if not found else 'a Junction on %s with %s, expected none' % (r['port'], sorted(found[0]['devices'])))
        if not found:
            return Result('junction', a, 'fail', 'no Junction on %s; the page draws: %s' % (r['port'], [(j['device'], j['port']) for j in derived().get('junctions', [])]))
        got = sorted(found[0]['devices'])
        if got != want:
            return Result('junction', a, 'fail', 'Junction on %s has %s, expected %s' % (r['port'], got, want))
        if 'stale' in r and bool(found[0].get('stale')) != bool(r['stale']):      # 2.128: a Junction of old data is stale
            return Result('junction', a, 'fail', 'Junction on %s is %s, expected %s' % (r['port'], 'stale' if found[0].get('stale') else 'current', 'stale' if r['stale'] else 'current'))
        return Result('junction', a, 'pass')
    if 'badge' in a:
        r = a['badge']
        present = r['node'] in derived()['badges']
        ok = present == r.get('present', True)
        return Result('badge', a, 'pass' if ok else 'fail',
                      '' if ok else 'badge on %s is %s, expected %s' % (r['node'], 'present' if present else 'absent',
                                                                       'present' if r.get('present', True) else 'absent'))
    if 'observation' in a:
        o = a['observation']
        remote = set(resolve_device(state, o['remote'] if isinstance(o['remote'], dict) else str(o['remote']))) if o.get('remote') else None      # the whole value is a Device key (it may contain ':'), also the explicit form
        hits = [x for x in state['observations'] if x['reporter'] == o['reporter'] and x['port'] == o['port']
                and (remote is None or x['device_id'] in remote)]
        ok = any(x['outcome'] == a['outcome'] and ('precision_lower' not in a or x['precision_lower'] == a['precision_lower'])
                 for x in hits)
        return Result('observation', a, 'pass' if ok else 'fail',
                      '' if ok else 'outcome %s (precision_lower %s) not found; observations: %s' % (
                          a['outcome'], a.get('precision_lower', 'any'), [(x['device'], x['outcome'], x['precision_lower']) for x in hits]))
    if 'link_attr' in a:
        # link_attr: {link: [a, b], attr: last_seen_port, vs_step: N, is: gt|eq} - an attribute of the link now, against
        # the same link at step N (e.g. "last_seen_port advanced since step 3", "did not advance")
        r = a['link_attr']
        prev = history.get(r['vs_step'])
        was = find_links(prev, *r['link']) if prev else []
        now = find_links(state, *r['link'])
        if not was or not now:
            return Result('link_attr', a, 'fail', 'link missing at step %s (%d) or now (%d)' % (r['vs_step'], len(was), len(now)))
        old, new = was[0]['attrs'].get(r['attr']), now[0]['attrs'].get(r['attr'])
        ok = (new is not None and old is not None and (new > old if r['is'] == 'gt' else new == old))
        return Result('link_attr', a, 'pass' if ok else 'fail',
                      '' if ok else '%s: step %s = %r, now = %r, expected %s' % (r['attr'], r['vs_step'], old, new, r['is']))
    if 'edge_id_same_as' in a:
        r = a['edge_id_same_as']
        prev = history.get(r['step'])
        if prev is None:
            return Result('edge_id_same_as', a, 'fail', 'step %s has no recorded state' % r['step'])
        was = find_links(prev, *r['link'])
        now = find_links(state, *r['link'])
        if not was or not now:
            return Result('edge_id_same_as', a, 'fail', 'link missing at step %s (%d) or now (%d)' % (r['step'], len(was), len(now)))
        ok = {l['id'] for l in was} & {l['id'] for l in now}
        return Result('edge_id_same_as', a, 'pass' if ok else 'fail',
                      '' if ok else 'edge ids differ: step %s %s, now %s' % (r['step'], sorted(l['id'] for l in was), sorted(l['id'] for l in now)))
    if 'port' in a:
        # lab spec 2.25 (8.3): a Port of a reporter: the Port id of an earlier step, the if_index, the item ids
        device, name = a['port'].split(':', 1)

        def one(st):
            found = [p for p in st.get('port_nodes') or [] if p['device'] == device and p['name'] == name and not p['pseudo']]
            return found[0] if len(found) == 1 else None

        now = one(state)
        if now is None:
            return Result('port', a, 'fail', 'no single Port %s' % a['port'])
        problems = []
        if 'same_id_as_step' in a:
            prev = one(history.get(a['same_id_as_step']) or {})
            if prev is None or prev['id'] != now['id']:
                problems.append('Port id %s, step %s had %s' % (now['id'], a['same_id_as_step'], prev and prev['id']))
        if 'if_index' in a and now['if_index'] != a['if_index']:
            problems.append('if_index %s, expected %s' % (now['if_index'], a['if_index']))
        if 'itemids' in a and now['itemids'] != a['itemids']:
            problems.append('itemids %s, expected %s' % (now['itemids'], a['itemids']))
        if 'items' in a:
            # lab 2.32 (8.3): `present` = the view finds items for the Port, `none` = it finds none
            if a['items'] not in ('present', 'none'):
                problems.append('items: %r, expected present or none' % (a['items'],))
            elif bool(now['itemids']) != (a['items'] == 'present'):
                problems.append('items %s: the view finds %s' % (a['items'], now['itemids'] or 'none'))
        if 'itemids_same_as' in a:
            r = a['itemids_same_as']
            other_device, other_name = r['port'].split(':', 1)
            prev_state = history.get(r['step']) or {}
            prev = [p for p in prev_state.get('port_nodes') or [] if p['device'] == other_device and p['name'] == other_name and not p['pseudo']]
            if len(prev) != 1 or sorted(prev[0]['itemids']) != sorted(now['itemids']) or not now['itemids']:
                problems.append('itemids %s, step %s had %s for %s' % (now['itemids'], r['step'], prev and prev[0]['itemids'], r['port']))
        return Result('port', a, 'fail' if problems else 'pass', '; '.join(problems))
    if 'device_count' in a:
        r = a['device_count']
        ids = device_ids(state, r['key'])
        n = len(ids)
        if n == r['equals'] and 'represented_by' in r:
            hosts = [x['host'] for x in state['device_nodes'] if x['id'] in ids]
            if hosts != [r['represented_by']]:
                return Result('device_count', a, 'fail', 'the Device of %s is represented by %s, expected host %s' % (r['key'], hosts, r['represented_by']))
        return Result('device_count', a, 'pass' if n == r['equals'] else 'fail',
                      '' if n == r['equals'] else '%d Device(s) for the key %s, expected %s' % (n, r['key'], r['equals']))
    if 'device_keys' in a:
        r = a['device_keys']
        ids = device_ids(state, r['device'])
        if len(ids) != 1:
            return Result('device_keys', a, 'fail', '%d Device(s) for %s, expected one' % (len(ids), r['device']))
        keys = next(n['keys'] for n in state['device_nodes'] if n['id'] == ids[0])
        want = sorted(re.sub(r'\{((?:proxy|pg):[^}]+)\}', lambda m: state.get('scope_ids', {}).get(m.group(1), m.group(0)), k) for k in r['equals'])    # {proxy:NAME}, {pg:NAME}: the id of the scope (task 183)
        return Result('device_keys', a, 'pass' if sorted(keys) == want else 'fail', '' if sorted(keys) == want else 'keys of %s: %s, expected %s' % (r['device'], sorted(keys), want))
    if 'device_class' in a:
        r = a['device_class']
        ids = device_ids(state, r['device'])
        if len(ids) != 1:
            return Result('device_class', a, 'fail', '%d Device(s) for %s, expected one' % (len(ids), r['device']))
        got = derived().get('device_classes', {}).get(str(ids[0])) or {'class': None, 'bits': []}
        problems = []
        if got['class'] != r['equals']:
            problems.append('class %s, expected %s' % (got['class'], r['equals']))
        if 'bits' in r and sorted(got['bits']) != sorted(r['bits']):
            problems.append('bits %s, expected %s' % (sorted(got['bits']), sorted(r['bits'])))
        return Result('device_class', a, 'fail' if problems else 'pass', '; '.join(problems))
    if 'candidate' in a:
        r = a['candidate']
        ids = device_ids(state, r['key'])
        n = candidate_pairs(state, ids, r['reason'])
        return Result('candidate', a, 'pass' if n == r['pairs'] else 'fail',
                      '' if n == r['pairs'] else '%d %s pair(s) among the %d Device(s) of the key %s, expected %s' % (n, r['reason'], len(ids), r['key'], r['pairs']))
    if 'replaced' in a:
        # task 176 (model §4.2, §8.4 2.159; C-301): the cause on a superseded link: `by` the link that took the port (null: none), `reporter` the host whose data replaced it (null: none),
        # `run: true` this run's run_id; `cleared: true` an active link (a revival) that has no cause any more
        r = a['replaced']
        x, y = r['link']
        ls = link_candidates(state, x, y, r.get('type'))
        problems = []
        if r.get('cleared'):
            active = [l for l in ls if l['state'] == 'active']
            left = [l for l in active if any(k in l['attrs'] for k in CAUSE)]
            if not active or left:
                problems.append('no active link %s - %s without a cause (found: %s)' % (x, y, [(l['ends'], l['state'], {k: l['attrs'].get(k) for k in CAUSE}) for l in ls]))
            return Result('replaced', a, 'fail' if problems else 'pass', '; '.join(problems))
        sup = [l for l in ls if l['state'] == 'superseded']
        if len(sup) != 1:
            return Result('replaced', a, 'fail', 'not one superseded link %s - %s (found: %s)' % (x, y, [(l['ends'], l['state']) for l in ls]))
        got = sup[0]['attrs']
        if r.get('by') is None:
            if 'superseded_by' in got:
                problems.append('superseded_by %s, expected none' % got['superseded_by'])
        else:
            by = [l['id'] for l in link_candidates(state, r['by'][0], r['by'][1]) if l['state'] == 'active']
            if got.get('superseded_by') not in by:
                problems.append('superseded_by %s, expected the active link %s - %s %s' % (got.get('superseded_by'), r['by'][0], r['by'][1], by))
        want_host = r.get('reporter')
        host = state['hostnames'].get(got['superseded_reporter']) if 'superseded_reporter' in got else None
        if host != want_host:
            problems.append('superseded_reporter %s (%s), expected %s' % (got.get('superseded_reporter'), host, want_host))
        if r.get('run') and (not got.get('superseded_run') or got.get('superseded_run') != ingest.get('run_id')):
            problems.append('superseded_run %r, expected the run %r' % (got.get('superseded_run'), ingest.get('run_id')))
        if 'superseded_user' in got:
            problems.append('superseded_user %s on a link that a run superseded' % got['superseded_user'])
        return Result('replaced', a, 'fail' if problems else 'pass', '; '.join(problems))
    if 'status' in a:
        f = a['status']
        v = ingest['summary']
        for part in f['field'].split('.'):
            v = v.get(part) if isinstance(v, dict) else None
        ok = v == f['equals']
        return Result('status', a, 'pass' if ok else 'fail', '' if ok else '%s = %r, expected %r' % (f['field'], v, f['equals']))
    if 'matches_reference' in a:
        ref = json.load(open(os.path.join(HERE, a['matches_reference'])))['state']
        cur = db.comparable(state)
        diffs = []
        for key in ('devices', 'represented_by'):
            if cur[key] != ref[key]:
                diffs.append('%s: only now %s, only in reference %s' % (key, _sub(cur[key], ref[key]), _sub(ref[key], cur[key])))
        if cur['ports'] != ref['ports']:
            for d in sorted(set(cur['ports']) | set(ref['ports'])):
                if cur['ports'].get(d) != ref['ports'].get(d):
                    diffs.append('ports of %s: now %s, reference %s' % (d, cur['ports'].get(d), ref['ports'].get(d)))
        now_l = [json.dumps(l, sort_keys=True) for l in cur['links']]
        ref_l = [json.dumps(l, sort_keys=True) for l in ref['links']]
        if now_l != ref_l:
            diffs.append('links: only now %s, only in reference %s' % ([x for x in now_l if x not in ref_l], [x for x in ref_l if x not in now_l]))
        return Result('matches_reference', a, 'fail' if diffs else 'pass', '; '.join(diffs))
    if 'snapshot_unchanged' in a:
        r = a['snapshot_unchanged']
        then, now = clocks_hist.get(r['since_step']), clocks_hist.get(step)
        keys = [k for k in now if k[0] == r['host']]
        bad = [k for k in keys if then is None or then.get(k) != now[k]]
        return Result('snapshot_unchanged', a, 'fail' if bad or not keys else 'pass',
                      'changed since step %s: %s' % (r['since_step'], bad) if bad else ('no snapshots of %s' % r['host'] if not keys else ''))
    return Result('unknown', a, 'fail', 'unknown assertion form: %s' % list(a))


def _sub(a, b):
    if isinstance(a, dict):
        return {k: v for k, v in a.items() if b.get(k) != v}
    return [x for x in a if x not in b]


def operator_commands(state, actions, port_id=None):
    """The calls of php/operator.php for the actions of a step key `operator` (lab spec 4.5, 2.21), by the Device ids of `state` (the state after the ingest of the
    previous step): [(action, args)]. A key that gives no Device, or a `merge`/`delete`/`dismiss` key that gives several, is a LabError."""
    def one(key):
        ids = device_ids(state, key)
        if len(ids) != 1:
            raise LabError('operator: the key %s gives %d Devices, one is needed' % (key, len(ids)))
        return ids[0]

    out = []
    for a in actions:
        kind = next(k for k in OPERATOR_ACTIONS if k in a)
        if kind == 'create_device':
            # lab spec 2.27: a manual Device through CTopologyPrototype::createDevice (the endpoint topology.devices.create); the class is written as the UI shows it
            body = a['create_device']
            args = {'name': body['name'], 'device_class': body['class'].strip().lower().replace(' ', '_'), 'ports': list(body.get('ports') or [])}
            for key, field in (('chassis', 'chassis_id'), ('mgmt_ip', 'mgmt_ip')):
                if body.get(key):
                    args[field] = str(body[key])
            out.append(('create_device', args))
        elif kind == 'link':
            # a Device is named by its name (sysname), a reporter's Device by its host name: the same key as in an assertion
            # the ends are resolved when the action runs (a Device created by an earlier action of the same step has its ports then)
            out.append(('link', {'ends': list(a['link'])}))
        elif kind == 'merge':
            ids = {str(k): one(k) for k in a['merge']}
            keep = ids[str(a['keep'])]
            out.append(('merge', {'keep': keep, 'remove': next(v for v in ids.values() if v != keep)}))
        elif kind == 'merge_group':
            ids = device_ids(state, a['merge_group'])
            if isinstance(a['keep'], dict):
                # 2.27: the Device that stays is named by its own key ({chassis: <mac>} or {sysname: <name>}), for a group whose Devices have no link (an ambiguous port)
                keeps = set(resolve_device(state, a['keep'])) & set(ids)
            else:
                keep_key, keep_port = split_end(a['keep'])
                keeps = set()
                for l in state['links']:
                    for idx in (0, 1):
                        if l['end_ports'][idx] == keep_port and l['end_devices'][idx] in resolve_device(state, keep_key):
                            keeps.add(l['end_devices'][1 - idx])
                keeps &= set(ids)
            if len(keeps) != 1:
                raise LabError('operator: keep %s names %d Devices of the group %s, one is needed' % (a['keep'], len(keeps), a['merge_group']))
            keep = next(iter(keeps))
            out.append(('merge_group', {'keep': keep, 'remove': [i for i in ids if i != keep]}))
        elif kind == 'dismiss':
            x, y = [one(k) for k in a['dismiss']]
            out.append(('dismiss', {'a': x, 'b': y}))
        elif kind == 'dismiss_group':
            out.append(('dismiss_group', {'ids': device_ids(state, a['dismiss_group'])}))
        else:
            out.append(('delete', {'id': one(a['delete'])}))
    return out


def run_operator(scenario, i, state, log, conn=None):
    """The step key `operator`: the actions run through CTopologyPrototype (php/operator.php), the code path of the UI endpoints, on the state left by the previous
    step's ingest and before this step's collection (lab spec 4.5, 2.21)."""
    actions = operator_actions(scenario.id, i, scenario.steps[i].get('operator'))
    if not actions:
        return
    if state is None:
        raise LabError('step %d: operator needs the state of a previous step' % i)
    port_id = (lambda device, port: db.port_node_id(conn, device, port) or db.port_node_id(conn, device, gen.long_name(port))) if conn is not None else None
    for action, args in operator_commands(state, actions, port_id):
        if action == 'link':
            ids = []
            for ref in args['ends']:
                device, port = ref.split(':', 1)
                nid = port_id(device, port) if port_id else None
                if nid is None:
                    raise LabError('operator: link end %s has no port in topo_nodes (ingest it first, or create the Device before)' % ref)
                ids.append(nid)
            args = {'a': str(ids[0]), 'b': str(ids[1])}
        p = subprocess.run(['php', os.path.join(HERE, 'php', 'operator.php'), action, json.dumps(args)], capture_output=True, text=True, timeout=120)
        try:
            answer = json.loads(p.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            answer = {'error': (p.stderr or p.stdout).strip()[:300]}
        if p.returncode or 'error' in answer:
            raise LabError('operator %s %s: the UI code path refused it: %s' % (action, args, answer.get('error')))
        log('  operator %s %s through CTopologyPrototype' % (action, json.dumps(args)))


def create_manual_links(conn, scenario, i, log):
    """zabbix_manual_link deviations enabled by step i: a manual physical_link between two existing ports, created through
    CTopologyPrototype::linkPorts() (php/manual_link.php), the code path of the UI endpoint."""
    new = scenario.states[i].active - (scenario.states[i - 1].active if i else set())
    gone = (scenario.states[i - 1].active if i else set()) - scenario.states[i].active
    out = []
    for dev_id in sorted(gone):
        if scenario.states[i].deviations[dev_id]['type'] == 'zabbix_manual_link':
            raise LabError('disabling zabbix_manual_link %s is not supported in v1' % dev_id)
    for dev_id in sorted(new):
        d = scenario.states[i].deviations[dev_id]
        if d['type'] != 'zabbix_manual_link':
            continue
        ids = []
        for ref in d['link']:
            dev, port = ref.split(':', 1)
            nid = db.port_node_id(conn, dev, port) or db.port_node_id(conn, dev, gen.long_name(port))
            if nid is None:
                raise LabError('deviation %s: port %s does not exist in topo_nodes yet (ingest it first)' % (dev_id, ref))
            ids.append(nid)
        p = subprocess.run(['php', os.path.join(HERE, 'php', 'manual_link.php'), str(ids[0]), str(ids[1])],
                           capture_output=True, text=True, timeout=120)
        try:
            answer = json.loads(p.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            answer = {'error': (p.stderr or p.stdout).strip()[:300]}
        if p.returncode or 'error' in answer:
            raise LabError('deviation %s: the UI code path refused the manual link: %s' % (dev_id, answer.get('error')))
        eid = db.edge_between(conn, ids[0], ids[1])
        log('  manual link %s - %s created through CTopologyPrototype::linkPorts (edge %s)' % (d['link'][0], d['link'][1], eid))
        out.append(eid)
    return out


PUSH = os.path.abspath(os.path.join(HERE, '..', 'discovery', 'push.py'))
PUSH_TIMEOUT = 300


def push_command(dev, name, settings):
    """The push.py call for one lab device (topology-3-push-delivery.md): it walks the device itself and sends the values of its rules
    to the trapper rules of host `name`, each with the time the walk finished (-T is push.py's own call to zabbix_sender)."""
    cmd = ['python3', PUSH, '--name', name, '--zabbix-host', name, '--mgmt-ip', dev['ip'], '--snmp-target', dev['ip'],
           '--snmp-port', str(settings.get('snmp_port', 161)), '--snmp-community', dev['community']]
    if settings.get('sender_server'):
        cmd += ['--sender-server', settings['sender_server']]
    if settings.get('sender_port'):
        cmd += ['--sender-port', str(settings['sender_port'])]
    if settings.get('sender_bin'):
        cmd += ['--sender-bin', settings['sender_bin']]
    return cmd


def run_push(name, dev, settings, log=print):
    """Run push.py for a host with transport: push. Returns (ok, detail): ok is push.py's exit status (0 = every rule was
    collected and sent); a failed collection sends nothing for the rule (the last snapshot stays), exactly what a failed SNMP
    poll does on the LLD side."""
    p = subprocess.run(push_command(dev, name, settings), capture_output=True, text=True, timeout=PUSH_TIMEOUT)
    detail = (p.stderr.strip() or p.stdout.strip()).splitlines()
    return p.returncode == 0, (detail[-1] if detail else 'exit code %d' % p.returncode)


def snapshot_ids(conn):
    """(host, rule itemid) -> (clock, rows_hash), for the snapshot_unchanged assertion."""
    out = {}
    for r in db.rows(conn, 'SELECT s.itemid, s.clock, s.rows_hash, h.host FROM topo_lld_snapshot s '
                           'JOIN items i ON i.itemid=s.itemid JOIN hosts h ON h.hostid=i.hostid'):
        out[(r['host'], r['itemid'])] = (r['clock'], r['rows_hash'])
    return out


PUSH_RULE_KEYS = ('topology.push.ports', 'topology.push.lldp')      # the rules the template has today


def left_ids(host, kind):
    """The rule itemids whose snapshot clock a poll of this kind must advance."""
    if kind == 'push':
        return [r for k, r in host['push'].items() if k in PUSH_RULE_KEYS]
    return host['rules'][kind]


DEFAULT_TIMEOUT = 60


def wait_for_clocks(left, before, clocks, timeout, now=time.time, sleep=time.sleep):
    """Wait until the snapshot clock of every rule in `left` ({rule id: label}) is newer than in `before`, at most `timeout` seconds from now (the
    "check now" of this master item, lab spec 8.1: the wait counts per master item). Returns the rules that did not advance."""
    left = dict(left)
    deadline = now() + timeout
    while left and now() < deadline:
        current = clocks()
        for r in list(left):
            if current.get(int(r), 0) > before.get(int(r), 0):
                del left[r]
        if left:
            sleep(0.3)
    return left


def effective_timeout(cli, settings):
    """The snapshot wait per master item in seconds (lab spec 8.1): the command-line `--timeout` wins, then `settings.timeout` of the lab file, then 60."""
    if cli is not None:
        return cli
    value = (settings or {}).get('timeout')
    if value is None:
        return DEFAULT_TIMEOUT
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise LabError('settings.timeout must be a number of seconds > 0, got %r' % (value,))
    return value


def reset_report(conn, mon, report, reset, log=print, settings=None):
    """`--reset` (lab spec 8.2) and its line in the report (8.4): the row count of each topo_* table right after it. Without `--reset` the report has no counts."""
    if not reset:
        return
    if settings is not None:
        db.apply_migrations(settings, log)       # server/014 part 3: before the clean, so the tables and columns are there
    db.reset_topo(conn, mon)
    report['topo_rows_after_reset'] = db.topo_counts(conn)
    log('reset: topo_* cleared')


def sys_exc_info_failed():
    return sys.exc_info()[0] is not None


@_with_runs_stopped
def run(scenario, settings, api, conn, reset=False, timeout=DEFAULT_TIMEOUT, log=print, argv=None, show_step=None):
    """`show_step` (lab spec 6.4a, 2.26): steps 0 to n run as in a test, but no assertion is evaluated for the report, the stand is not stopped at the end, the item intervals of the hosts stay as the
    templates have them and the freshness macro of the scenario stays set (`labsim down` restores it)."""
    show = show_step is not None
    if not server_running():
        raise LabError('zabbix_server is not running; the runner polls through it')
    report = {'scenario': scenario.id, 'title': scenario.title, 'steps': []}
    if argv is not None:
        report['command_line'] = list(argv)          # all arguments of the runner (lab spec 8.4)
    ctl.up(scenario, settings, log, mode='show' if show else 'run')
    manifest = json.load(open(os.path.join(ctl.DATA_DIR, scenario.id, 'manifest.json')))
    mon = sorted(manifest['devices'])
    history, clocks_hist = {}, {}
    # the assertion `port` with `itemids` or `itemids_same_as` needs the items that the view finds (model §3.2, 2.93)
    wants_port_items = any(isinstance(a, dict) and 'port' in a and ('itemids' in a or 'itemids_same_as' in a or 'items' in a)
                           for st in scenario.steps for a in st.get('assert') or [])
    try:
        ms = zbx.masters(api, mon)
        transport = {d: scenario.states[0].devices[d]['zabbix']['transport'] for d in mon}
        for dev in mon:
            if transport[dev] == 'push':
                missing = [k for k in PUSH_RULE_KEYS if k not in (ms.get(dev) or {}).get('push', {})]
                if missing:
                    raise LabError('host %s has no trapper rule %s (run "provision" first, with the push template)' % (dev, ', '.join(missing)))
            elif not ms.get(dev) or not ms[dev]['core']:
                raise LabError('host %s has no topology.walk.core item (run "provision" first)' % dev)
        zbx.restore_fresh_macro(api, FRESH_FILE, log)          # what a killed earlier run left
        if scenario.sources is not None:
            zbx.set_sources(api, ms, scenario.sources, SOURCES_FILE, log)
            report['sources'] = scenario.sources
        report['transport'] = scenario.transport or 'per lab.yaml'
        if not show:
            zbx.suspend_schedule(api, ms, SCHEDULE_FILE, log)
            report['schedule_suspended'] = True
        if scenario.freshness_seconds is not None:
            before, during = zbx.set_fresh_macro(api, scenario.freshness_seconds, FRESH_FILE, log)
            report['freshness_macro'] = {'before': before, 'during': during, 'after': None}
        if reset:
            # after the schedule is suspended and the rules are set: a poll Zabbix made on its own before that, with the old
            # rules, would otherwise leave a snapshot behind (an empty one for a rule that is now off)
            reset_report(conn, mon, report, reset, log, settings)
            report['problems_closed'] = zbx.close_problems(api, log)
        for i, step in enumerate(scenario.steps):
            if show and i > show_step:
                break
            log('step %d: %s' % (i, step.get('note', '')))
            sr = {'step': i, 'note': step.get('note', ''), 'assertions': [], 'errors': []}
            report['steps'].append(sr)
            run_reads = [db.run_row(conn)]          # lab spec 8.2: no other run in the step; read 1, before its first change
            try:
                run_operator(scenario, i, history.get(i - 1), log, conn)          # lab spec 4.5 (2.21): after the ingest of the previous step, before this step's collection
            except LabError as e:
                sr['errors'].append(str(e))
            if step.get('freshness_seconds') is not None:
                # lab spec 8.5 (2.28): the threshold from this step on, with the same original-state file and restore as the scenario setting (`down` or the end of the run puts it back)
                before, during = zbx.set_fresh_macro(api, step['freshness_seconds'], FRESH_FILE, log)
                previous = report.get('freshness_macro')
                report['freshness_macro'] = {'before': previous['before'] if previous else before, 'during': during, 'after': None, 'from_step': i}
            faults = step.get('faults') or {}
            for dev, f in faults.items():
                if f in (None, 'none'):
                    ctl.fault(dev, 'none', settings, log)
            # a trigger on a change of value ("Link down") needs the old value: the status items of the links that a later `link_severity` assertion of this step looks at are polled once now,
            # before the data changes (task 104)
            pre = [a['link_severity']['link'] for a in step.get('assert') or [] if 'link_severity' in a and history.get(i - 1)]
            status_ids = set()
            if pre:
                try:
                    ids = status_ids
                    ends = run_derived()['links']
                    for ref in pre:
                        wanted = {str(y['id']) for y in find_links(history[i - 1], ref[0], ref[1], 'physical_link')}
                        for l in [x for x in ends if x['edge_id'] in wanted][:1]:
                            ids.update(str(x) for x in l.get('status_items') or [])
                    if ids:
                        zbx.check_now(api, sorted(ids))
                        time.sleep(6)
                        log('  polled %d status item(s) before the data changes' % len(ids))
                except LabError as e:
                    sr['errors'].append('status items: %s' % e)
            ctl.step(i, log)
            for dev, f in faults.items():
                if f not in (None, 'none'):
                    ctl.fault(dev, f, settings, log)

            # `delay: N` (task 078, old snapshots): N seconds before the polls of the step, so that the snapshot of a faulted device, which is not polled again, is older than
            # the freshness threshold when the others are polled just now
            if step.get('delay'):
                log('  waiting %s s before the polls' % step['delay'])
                time.sleep(float(step['delay']))
            # what to poll: devices whose data changed (all of them at step 0), and faulted devices (to see the failure); `poll_all: true` polls every monitored device
            # (the core rules), whether its data changed or not, so that a scenario with a short freshness threshold has no old snapshot but the one it wants
            polled = {}
            for dev in mon:
                masters = ['core', 'fdb'] if i == 0 else manifest['devices'][dev]['step_masters'][i]
                if step.get('poll_all') and not masters and dev not in scenario.states[i].faults:      # a device that stays faulted from an earlier step is not polled
                    masters = ['core']
                if faults.get(dev) not in (None, 'none'):
                    masters = ['core']
                if step.get('poll_all') and dev in scenario.states[i].faults and faults.get(dev) in (None, 'none') and dev not in faults:
                    masters = []      # `poll_all`: a device that stays faulted from an earlier step is not polled (its snapshot stays old, and a poll would only wait for the timeout)
                if masters:
                    polled[dev] = masters
            want_unsupported = (step.get('wait') or {}).get('unsupported') or [d for d, f in faults.items() if f not in (None, 'none')]
            # One master item at a time, in a fixed order, each started in a later second than the previous snapshot's
            # clock: all snapshot clocks of a step are then distinct and ordered the same way in every run. Ingest counts
            # a device as updated when its attrs change, and last_seen (= snapshot clock) is one of them, so two clocks
            # landing in the same second (or not) would change `devices_updated` from run to run.
            # The standard interface discovery rule (no topology type, model §3.2, 2.93): the items of the ports, which the view finds. It has no snapshot; a run of the rule
            # shows as the `lastcheck` of its items (db.rule_lastchecks). Once, at step 0, all rules at the same time with a wait of their own: a rule that is slow must not
            # eat the time of the step. A rule that does not answer is only reported.
            if i == 0:
                ifdisc = {ms[dev]['ifdisc']['itemid']: dev for dev in sorted(polled) if ms[dev].get('ifdisc')}
                if ifdisc:
                    # The rule keeps "Discard unchanged with heartbeat" (FR-B D-23): an unchanged value is not processed again, so a rule that has made its items
                    # usually gives no new `lastcheck`; it gets a short wait for a changed value (ports a scenario adds), a rule without items gets the long one.
                    before = db.rule_lastchecks(conn, ifdisc)
                    zbx.check_now(api, list(ifdisc))
                    start = time.time()
                    while time.time() < start + 45:
                        now_checks = db.rule_lastchecks(conn, ifdisc)
                        if all(now_checks.get(int(r), 0) > before.get(int(r), 0) or (before.get(int(r), 0) > 0 and time.time() > start + 10) for r in ifdisc):
                            break
                        time.sleep(1)
                    missing = sorted(dev for r, dev in ifdisc.items() if not db.rule_lastchecks(conn, [r]).get(int(r)))
                    template = (settings.get('zabbix') or {}).get('template_interfaces')
                    if missing and template and zbx.reseed_interface_rule(api, template, log):
                        # a rule that has made no item and whose value is the one it processed last (a fresh database) is made to process the next value
                        zbx.check_now(api, [r for r, dev in ifdisc.items() if dev in missing])
                        end = time.time() + 45
                        while time.time() < end and any(not db.rule_lastchecks(conn, [r]).get(int(r)) for r, dev in ifdisc.items() if dev in missing):
                            time.sleep(1)
                        missing = sorted(dev for r, dev in ifdisc.items() if not db.rule_lastchecks(conn, [r]).get(int(r)))
                    if missing:
                        log('  note: the interface discovery rule has made no items yet for %s (the items of their ports come later)' % ', '.join(missing))
            # The wait counts per master item, from its own "check now" (lab spec 8.1, task 040): a stand with many hosts polled one at a time needs no
            # larger value (the office stand: 28 master items, about 5 s each).
            wait_timeout = float((step.get('wait') or {}).get('timeout', timeout))
            pending, waited_for = {}, []
            last_clock = max(db.snapshot_clocks(conn).values(), default=0)
            for dev in sorted(polled):
                if dev in want_unsupported:
                    continue
                # A push host has one "poll": push.py walks the device and sends every rule. A LLD host has a master item per
                # kind (core, fdb) that "check now" runs.
                kinds = ['push'] if transport[dev] == 'push' else sorted(polled[dev])
                for m in kinds:
                    if m != 'push' and not ms[dev].get(m):
                        continue
                    while time.time() < last_clock + 1.05:
                        time.sleep(0.1)
                    before = db.snapshot_clocks(conn)
                    if m == 'push':
                        ok, detail = run_push(dev, scenario.states[i].devices[dev], settings, log)
                        if not ok:
                            sr['errors'].append('push.py failed for %s: %s' % (dev, detail))
                            continue
                        left = {r: '%s push rule %s' % (dev, r) for r in left_ids(ms[dev], m)}
                    else:
                        zbx.check_now(api, [ms[dev][m]['itemid']])
                        left = {r: '%s %s rule %s' % (dev, m, r) for r in ms[dev]['rules'][m]}
                    waited_for += sorted(left.values())
                    left = wait_for_clocks(left, before, lambda: db.snapshot_clocks(conn), wait_timeout)
                    pending.update(left)
                    done = db.snapshot_clocks(conn)
                    last_clock = max([last_clock] + [done.get(int(r), 0) for r in left_ids(ms[dev], m)])
            unsupported_seen = set()
            for dev in sorted(want_unsupported):
                if dev not in polled:
                    continue
                if transport[dev] == 'push':
                    # push.py fails the collection (nothing is sent for the rule, the snapshots stay): that is "the poll failed"
                    ok, detail = run_push(dev, scenario.states[i].devices[dev], settings, log)
                    if not ok:
                        unsupported_seen.add(dev)
                        sr.setdefault('failure_seen', {})[dev] = detail
                else:
                    zbx.check_now(api, [ms[dev]['core']['itemid']])
            waited_for = sorted(waited_for)
            deadline = time.time() + wait_timeout          # the faulted devices: one wait after their polls
            while time.time() < deadline and len(unsupported_seen) < len(want_unsupported):
                for dev in want_unsupported:
                    if dev in unsupported_seen or transport[dev] == 'push':
                        continue
                    hs = api.call('host.get', {'filter': {'host': [dev]}, 'output': ['hostid'],
                                               'selectInterfaces': ['error', 'available', 'errors_from', 'disable_until']})
                    it = api.call('item.get', {'itemids': ms[dev]['core']['itemid'], 'output': ['state', 'error']})[0]
                    iface = hs[0]['interfaces'][0]
                    # A timed-out SNMP poll does not make the item unsupported: Zabbix marks the interface (errors_from,
                    # disable_until) and only later flips `available`. Any of these counts as "the poll failed".
                    if it['state'] == '1' or it['error'] or iface['error'] or iface['available'] == '2' \
                            or iface['errors_from'] != '0' or iface['disable_until'] != '0':
                        unsupported_seen.add(dev)
                        sr.setdefault('failure_seen', {})[dev] = it['error'] or iface['error'] or \
                            ('interface errors_from=%s available=%s' % (iface['errors_from'], iface['available']))
                time.sleep(1)
            # Lab spec 2.25 (task 089): `poll_interface_discovery: [<device>, ...]` polls the standard interface discovery rule (the one with the port items) of these devices, after the master
            # items of the step. Without the key the rule is polled only at step 0: after an ifIndex change the two PORTS rules show the time between their polls.
            wanted_ifdisc = {ms[d]['ifdisc']['itemid']: d for d in step.get('poll_interface_discovery') or [] if (ms.get(d) or {}).get('ifdisc')}
            for d in step.get('poll_interface_discovery') or []:
                if not (ms.get(d) or {}).get('ifdisc'):
                    sr['errors'].append('poll_interface_discovery: %s has no interface discovery rule' % d)
            if wanted_ifdisc:
                time.sleep(max(0.0, last_clock + 1.05 - time.time()))
                before = db.rule_lastchecks(conn, wanted_ifdisc)
                zbx.check_now(api, list(wanted_ifdisc))
                waited_for += ['%s interface discovery rule %s' % (d, r) for r, d in sorted(wanted_ifdisc.items())]
                end = time.time() + wait_timeout
                while time.time() < end and any(db.rule_lastchecks(conn, wanted_ifdisc).get(int(r), 0) <= before.get(int(r), 0) for r in wanted_ifdisc):
                    time.sleep(1)
                for r, d in sorted(wanted_ifdisc.items()):
                    if db.rule_lastchecks(conn, [r]).get(int(r), 0) <= before.get(int(r), 0):
                        pending['ifdisc %s' % r] = '%s interface discovery rule %s' % (d, r)
            if pending:
                sr['errors'].append('timeout (%ss per master item) waiting for snapshots of: %s' % (int(wait_timeout), sorted(pending.values())))
            for dev in want_unsupported:
                if dev not in unsupported_seen:
                    sr['errors'].append('timeout: %s did not fail the poll' % dev)
            sr['waited_for'] = waited_for

            seconds = (step.get('wait') or {}).get('seconds')
            until = bool((step.get('wait') or {}).get('until'))      # poll-until: the link assertions below are re-evaluated until they hold, `seconds` is the longest wait
            if seconds and not until:
                log('  waiting %s s' % seconds)
                time.sleep(seconds)
                sr['waited_seconds'] = seconds

            try:
                create_manual_links(conn, scenario, i, log)
            except LabError as e:
                sr['errors'].append(str(e))
            run_reads.append(db.run_row(conn))          # read 2: right before the run of the runner
            ingest = run_ingest(settings, keep_stopped=True)
            state = db.natural_state(conn)
            if wants_port_items:
                # model §3.2 (2.93): the items of a port are not stored; the assertion `port` reads those that the view finds (lab spec 8.3)
                found_items = run_derived(port_items=True).get('port_items') or {}
                for port_node in state['port_nodes']:
                    port_node['itemids'] = sorted(found_items.get(str(port_node['id']), []))
            run_reads.append(db.run_row(conn))          # read 3: after the read of the stored state
            if None not in run_reads:                   # no run row before the first run of a database: nothing to compare
                sr['run_reads'] = run_reads
                other = db.foreign_run(run_reads, ingest, 'step')
                if other is not None:
                    sr['errors'].append(other)
            history[i] = state
            clocks_hist[i] = snapshot_ids(conn)
            sr['ingest_status'] = ingest
            sr['snapshot_clocks'] = {'%s/%s' % k: v[0] for k, v in clocks_hist[i].items()}
            sr['links'] = [{k: l[k] for k in ('id', 'type', 'ends', 'discovered_via', 'state', 'far_port_reason')} for l in state['links']]
            sr['observations'] = state['observations']
            sr['natural_state'] = db.comparable(state)
            sr['neighbor_outcomes'] = sorted(([o['reporter'], o['port'], o['device'], o['outcome']] for o in state['observations']),
                                             key=lambda row: [str(v) for v in row])
            sr['snapshot_rows'] = zbx.snapshot_rows(api)          # task 177: through the API (API §10), was SQL
            sr['id_names'] = db.id_names(conn)          # for compare-reports: ids by natural keys (lab spec 8.4)
            derived_cache = {}

            def derived():
                if 'd' not in derived_cache:
                    derived_cache['d'] = run_derived()
                return derived_cache['d']

            load_asserts = [a['link_load'] for a in step.get('assert') or [] if 'link_load' in a]
            counter_links = [a[k] for a in step.get('assert') or [] for k in ('link_load', 'link_severity') if k in a]
            load_error, load_polls = None, None

            def counter_ids():
                ends = run_derived()['links']
                ids = set()
                for r in counter_links:
                    for l in [x for x in ends if x['edge_id'] in {str(y['id']) for y in find_links(state, r['link'][0], r['link'][1], 'physical_link')}][:1]:
                        for side in (l.get('load_items') or {}).values():
                            ids.update(str(side[k]) for k in ('in', 'out') if side and side.get(k))
                return ids

            if status_ids:
                # the second value of the status items, after the data changed: ONE poll, so that the last two values differ (a third equal value would close the problem again)
                zbx.check_now(api, sorted(status_ids))
                time.sleep(8)
                log('  polled %d status item(s) after the data changed' % len(status_ids))
            if until and counter_links:
                # poll-until (lab spec 9 S6): every round reads a fresh counter pair (which also polls the items the template triggers use) and evaluates the
                # link assertions; the step ends when all hold or after `seconds`. The result below is the evaluation after the last round.
                t_end, rounds = time.time() + seconds, 0
                link_forms = [a for a in step.get('assert') or [] if set(a) & {'link_items', 'link_load', 'link_severity'}]
                while True:
                    rounds += 1
                    round_start = time.time()
                    try:
                        read_fresh_counters(api, conn, counter_ids(), log)
                    except LabError:
                        pass                                                     # reported by the final evaluation below
                    derived_cache.clear()
                    ok = True
                    for a in link_forms:
                        try:
                            ok = ok and evaluate(a, state, ingest, history, clocks_hist, i, derived).status == 'pass'
                        except LabError:
                            ok = False
                    if ok or time.time() >= t_end:
                        break
                    time.sleep(max(0, round_start + COUNTER_POLL_GAP - time.time()))       # a round is at least 30 s: a poll every few seconds would change the 15-minute average of the trigger
                sr['waited_seconds'] = int(time.time() - (t_end - seconds))
                sr['wait_rounds'] = rounds
                log('  link assertions %s after %d round(s), %d s' % ('hold' if ok else 'do not hold', rounds, sr['waited_seconds']))
            if load_asserts and not (until and counter_links):
                # the counters of the ends of the asserted links are read from a fresh pair (lab spec 9 S6 "Load reading"), then the UI reads them
                try:
                    load_polls = read_fresh_counters(api, conn, counter_ids(), log)
                    sr['load_polls'] = load_polls
                    log('  counters read from a fresh pair after %d poll(s)' % load_polls)
                except LabError as e:
                    load_error = str(e)
                derived_cache.clear()
            for a in [] if show else step.get('assert') or []:          # a show evaluates no assertion (lab spec 6.4a); the `until` rounds above only decide how long the step waits
                if load_error and 'link_load' in a:
                    res = Result('link_load', a, 'fail', load_error)
                    sr['assertions'].append(res.as_dict())
                    log('  FAIL    link_load %s %s' % (json.dumps(a, default=str)[:110], load_error))
                    continue
                try:
                    res = evaluate(a, state, ingest, history, clocks_hist, i, derived)
                except LabError as e:
                    res = Result(next(iter(a)), a, 'fail', str(e))
                sr['assertions'].append(res.as_dict())
                log('  %-7s %s' % (res.status.upper(), (res.message if res.status == 'pending' else
                                                          '%s %s %s' % (res.kind, json.dumps(a, default=str)[:110], res.message))[:300]))
            if load_asserts and not show:
                # the values behind link_load (bit/s, speed and %: what the UI reads from the items of the two ends), in the report
                sr['load_measured'] = []
                try:
                    all_links = {l['edge_id']: l for l in derived()['links']}
                    for r in load_asserts:
                        for l in find_links(state, r['link'][0], r['link'][1], 'physical_link')[:1]:
                            d = all_links.get(str(l['id'])) or {}
                            sr['load_measured'].append({'link': r['link'], 'detail': d.get('load_detail')})
                            for side in ('local', 'remote'):
                                v = (d.get('load_detail') or {}).get(side) or {}
                                log('  load %s of %s: in %s bit/s, out %s bit/s, speed %s bit/s, %s %%' % (side, r['link'], v.get('in'), v.get('out'), v.get('speed'), v.get('percent')))
                except LabError as e:
                    sr['load_measured'].append({'error': str(e)})
            for e in sr['errors']:
                log('  ERROR   ' + e)
    except BaseException:
        if show:
            ctl.down(log)           # a show that failed on the way leaves no half stand; the macro is restored below
        raise
    finally:
        if not show:
            ctl.down(log)
        zbx.restore_schedule(api, SCHEDULE_FILE, log)
        zbx.restore_sources(api, SOURCES_FILE, log)
        if not show or sys_exc_info_failed():
            after = zbx.restore_fresh_macro(api, FRESH_FILE, log)
            if after is not None and 'freshness_macro' in report:
                report['freshness_macro']['after'] = after
    return report


def exit_code(report):
    bad = False
    for s in report['steps']:
        if s['errors']:
            bad = True
        if any(a['result'] == 'fail' for a in s['assertions']):
            bad = True
    return 1 if bad else 0


def _identity(rows):
    """The identity bytes of a snapshot: {#LOC_CHASSIS} and {#REM_CHASSIS} of every row, in order."""
    return [[r.get('loc_chassis'), r.get('rem_chassis')] for r in rows]


def compare_transports(a, b):
    """Differences between two reports of one scenario, one run per transport (topology-3-push-delivery.md "Acceptance criteria":
    Equivalence and Identity bytes). Compared by natural keys, per step: Devices, Ports, links of both types with their state,
    represented_by targets, the outcome of every observation, and the identity fields of every snapshot both runs have.
    Returns a list of strings, empty when the runs are equivalent."""
    out = []
    if a['scenario'] != b['scenario'] or len(a['steps']) != len(b['steps']):
        return ['reports are not of the same scenario and step count']
    for x, y in zip(a['steps'], b['steps']):
        at = 'step %d' % x['step']
        for key in ('devices', 'ports', 'represented_by', 'links'):
            if x['natural_state'][key] != y['natural_state'][key]:
                out.append('%s: %s differ: %s: %s, %s: %s' % (at, key, a.get('transport'), json.dumps(x['natural_state'][key], sort_keys=True),
                                                           b.get('transport'), json.dumps(y['natural_state'][key], sort_keys=True)))
        if x['neighbor_outcomes'] != y['neighbor_outcomes']:
            out.append('%s: observation outcomes differ: only in %s: %s; only in %s: %s' % (
                at, a.get('transport'), [o for o in x['neighbor_outcomes'] if o not in y['neighbor_outcomes']],
                b.get('transport'), [o for o in y['neighbor_outcomes'] if o not in x['neighbor_outcomes']]))
        for key in sorted(set(x['snapshot_rows']) | set(y['snapshot_rows'])):
            if key not in x['snapshot_rows'] or key not in y['snapshot_rows']:
                out.append('%s: snapshot %s only in %s' % (at, key, a.get('transport') if key in x['snapshot_rows'] else b.get('transport')))
            elif _identity(x['snapshot_rows'][key]) != _identity(y['snapshot_rows'][key]):
                out.append('%s: identity bytes of snapshot %s differ: %s: %s, %s: %s' % (
                    at, key, a.get('transport'), _identity(x['snapshot_rows'][key]), b.get('transport'), _identity(y['snapshot_rows'][key])))
    return out


_VOLATILE = {'failure_seen', 'id', 'edge_id', 'started_at', 'finished_at', 'run_id', 'snapshot_clocks', 'waited_for', 'last_seen', 'itemids',
             'hostid', 'itemid', 'at', 'device_id', 'end_devices', 'device_nodes', 'waited_seconds', 'wait_rounds', 'load_polls', 'node_ids', 'load_measured',
             'command_line', 'topo_rows_after_reset', 'id_names', 'run_reads'}


ITEM_ID_MAPS = ('by_rule',)                       # maps keyed by an item id
NODE_ID_FIELDS = ('kept', 'removed', 'kept_target', 'removed_target', 'skipped', 'device', 'port')    # fields that hold node ids


def _derived_item_names(report, current=None):
    """Item names of a report written before `id_names` (task 041): the host and the kind of each rule come from `waited_for` ('<host> <kind> rule
    <itemid>'); the rank of the rule among the rules of that host and kind (by id) gives its key, from `current` ({(host, kind): [key, ...]} sorted by
    item id, the rules of the current provisioning; the template creates them in the same order). Without `current`: '<host>:<kind>#<rank>'."""
    seen = {}
    for step in report.get('steps', []):
        for entry in step.get('waited_for') or []:
            parts = entry.rsplit(' ', 3)
            if len(parts) == 4 and parts[2] == 'rule':
                seen.setdefault((parts[0], parts[1]), set()).add(int(parts[3]))
    names = {}
    for (host, kind), ids in seen.items():
        keys = (current or {}).get((host, kind))
        for rank, itemid in enumerate(sorted(ids)):
            names[str(itemid)] = '%s:%s' % (host, keys[rank]) if keys and rank < len(keys) else '%s:%s#%d' % (host, kind, rank)
    return names


def name_ids(report, current_rules=None):
    """A copy of the report where the ids that `normalize_report` keeps are replaced by natural names (lab spec 8.4): the keys of `by_rule` maps (item
    ids) by `<host>:<item key>`, the node ids of NODE_ID_FIELDS by the natural key of the node. The names come from the report's own `id_names` (written
    since task 041), else derived (_derived_item_names)."""
    derived = None

    def items_of(step):
        nonlocal derived
        names = (step.get('id_names') or {}).get('items')
        if names:
            return names
        if derived is None:
            derived = _derived_item_names(report, current_rules)
        return derived

    def walk(obj, items, nodes, parent=None):
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                key = items.get(str(k), k) if parent in ITEM_ID_MAPS else k
                out[key] = walk(v, items, nodes, k)
            return out
        if isinstance(obj, list):
            return [walk(x, items, nodes, parent) for x in obj]
        if parent in NODE_ID_FIELDS and isinstance(obj, (int, str)) and str(obj) in nodes:
            return nodes[str(obj)]
        return obj

    out = dict(report)
    out['steps'] = []
    for step in report.get('steps', []):
        names = step.get('id_names') or {}
        out['steps'].append(walk(step, items_of(step), names.get('nodes') or {}))
    return out


def diff_reports(a, b, path=''):
    """Two normalized reports: (differences, new fields). A key that only one report has is a new field (lab spec 8.4), not a difference; each entry is a
    path and the report that has it ('a' or 'b'). Everything else that is not equal is a difference."""
    diffs, new = [], []
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b), key=str):
            if k not in b:
                new.append((path + '/' + str(k), 'a'))
            elif k not in a:
                new.append((path + '/' + str(k), 'b'))
            else:
                d, n = diff_reports(a[k], b[k], path + '/' + str(k))
                diffs += d
                new += n
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            d, n = diff_reports(x, y, '%s[%d]' % (path, i))
            diffs += d
            new += n
    elif a != b:
        diffs.append(path or '/')
    return diffs, new


def normalize_report(obj):
    """A report without clocks and ids, for comparing two runs (topology-4-lab-simulator.md "Acceptance criteria")."""
    if isinstance(obj, dict):
        return {k: normalize_report(v) for k, v in obj.items() if k not in _VOLATILE}
    if isinstance(obj, list):
        return [normalize_report(x) for x in obj]
    return obj
