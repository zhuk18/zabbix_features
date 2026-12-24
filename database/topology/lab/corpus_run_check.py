#!/usr/bin/env python3
"""Task 216 part 3: the C run over the vendor corpus, one walk at a time, without SNMP.

For every walk of corpus/librenms/ (but for the sources of NOT_PUSHED): reset the topology tables; make one host with the name and the interface address that C1 gives it, with five trapper discovery rules (device, ports, cdp, lldp, mndp: the sources of the step parameter, D137) that have the keys and the topology
prototypes of "Topology by SNMP"; push with `zabbix_sender` what the native step (`topo_step`, the parameters of the template) gives for each source; wait for the snapshots; request one C run; compare the
stored topology with `expected/corpus/<walk>.json`, the fingerprint of the same walk replayed through SNMP (task 215). A source that the step rejects gets no value, as its rule gets none in C1. The server
stays up. The automatic runs are stopped for the time of the check, as in expected_check.py.

    corpus_run_check.py [--files a,b | --core] [--save DIR]     --core: the walks of stands/corpus/core.txt (C1-core, 50 walks; task 240_fix); exit 0 equal, 1 differences (by natural key) or a walk that failed, 2 usage or setup error

Needs ZBX_TOKEN, the server with StartTopologyManagers >= 1, bin/zabbix_sender and topo_step. It empties the topology tables of the lab database: restore the stand that was there afterwards
(`labsim run R1 --reset`).
"""
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, '..', 'corpus'))
import corpus_rows_check as rows_check
import expected_check
from labsim import bench, c1, corpus, db, model, runner, zbx
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import topo_prototype   # noqa: E402

# Sources that are not pushed, so that the walk matches what the SNMP path stores (task 216, decided by Dima 2026-12-16). smartax: the server reads only the first 10 ifIndex values of its ifTable over
# SNMP (one GETBULK) and no ifType, so its Ports rule fails in C1 ("the SNMP walk holds no ifType"); offline the step reads all 42 ports. corpus_rows_check.py keeps the 42 rows: they are the step's.
NOT_PUSHED = {'smartax': ('ports',)}
# The topology prototype of the rule topology.<source> (kind: 5 Device, 1 Ports, 2 Neighbors). The order matters: the C run reads the neighbor rows by itemid, and a link that LLDP and CDP both report
# keeps the protocol read first. On a host linked to "Topology by SNMP" the CDP rule is the older one (37 of 39 such hosts of the lab), so it is created first here.
# mndp (D137, server/041): the template has the source in its step parameter, so the corpus host gets the rule too; its neighbor rows are read after those of the protocols that the table of the claim prefers
KINDS = {'device': 5, 'ports': 1, 'cdp': 2, 'lldp': 2, 'mndp': 2}
# the lab's own server configuration (StartTopologyManagers=1; the file in conf/ keeps the default 0, lab/ENVIRONMENT.md)
SERVER_CONF = os.path.join(HERE, 'run', 'zabbix_server.conf')
if not os.path.exists(SERVER_CONF):
    SERVER_CONF = os.path.abspath(os.path.join(HERE, '..', '..', '..', 'conf', 'zabbix_server.conf'))
SERVER = os.path.abspath(os.path.join(HERE, '..', '..', '..', 'src', 'zabbix_server', 'zabbix_server'))


def step_values(path, parameters, roots, scratch):
    """{source: the text that the step gives} for the sources that it does not reject."""
    walk = rows_check.write_walk(path, roots, scratch)
    out = {}
    for params in parameters:
        p = subprocess.run([rows_check.STEP, walk] + list(params), capture_output=True)
        if p.returncode == 0:
            out[params[0]] = p.stdout.rstrip(b'\n')
        elif p.returncode != 1:
            raise RuntimeError('topo_step failed (status %d): %s' % (p.returncode, p.stderr.decode(errors='replace')[-300:]))
    return out


def make_host(api, name, ip, groupid):
    hostid = api.call('host.create', {'host': name, 'groups': [{'groupid': groupid}], 'tags': zbx.with_stand([], 'corpus'),
                                      'interfaces': [{'type': 2, 'main': 1, 'useip': 1, 'ip': ip, 'dns': '', 'port': '161', 'details': {'version': 2, 'bulk': 1, 'community': name}}]})['hostids'][0]
    for source, kind in KINDS.items():
        itemid = api.call('discoveryrule.create', {'hostid': hostid, 'name': 'Topology ' + source, 'key_': 'topology.' + source, 'type': 2,
                                                   'lifetime_type': 1, 'enabled_lifetime_type': 1})['itemids'][0]
        topo_prototype.set_topology(api.call, itemid)
    return int(hostid)


def push(name, values, clock, wait=60):
    """Send the values; a rule that the server does not know yet is tried again after a reload of the configuration cache."""
    deadline = time.time() + wait
    for source, value in values.items():
        line = b'%s\ttopology.%s\t%d\t%s\n' % (name.encode(), source.encode(), clock, value.replace(b'\n', b' '))
        while True:
            with tempfile.NamedTemporaryFile('wb', suffix='.txt') as f:
                f.write(line)
                f.flush()
                out = subprocess.run([bench.SENDER, '-z', '127.0.0.1', '-p', '10051', '-T', '-i', f.name], capture_output=True, text=True, timeout=120).stdout
            if 'failed: 0' in out:
                break
            if time.time() > deadline:
                raise RuntimeError('zabbix_sender %s %s: %s' % (name, source, out.strip()[-300:]))
            time.sleep(0.5)


def wait_snapshots(conn, hostid, name, values, clock, resends=None, wait=120, again=10):
    """Wait for one snapshot of each pushed source. A value that the server takes before its whole configuration is reloaded leaves no snapshot; what is missing after `again` seconds is sent once more,
    and the walk says so; resends[name] counts the values sent again (D117 item 7)."""
    started = time.time()
    resent = False
    while True:
        conn.commit()      # a new read view
        seen = {r['key_'][len('topology.'):] for r in db.rows(conn, 'SELECT i.key_ FROM topo_lld_snapshot s JOIN items i ON i.itemid = s.itemid WHERE s.hostid = %s AND s.clock >= %s', (hostid, clock))}
        missing = {k: v for k, v in values.items() if k not in seen}
        if not missing:
            return
        if not resent and time.time() > started + again:
            print('    %s: no snapshot %d s after the push, sent again: %s' % (name, again, ', '.join(missing)), flush=True)
            if resends is not None:
                resends[name] = len(missing)
            push(name, missing, int(time.time()))
            resent = True
        if time.time() > started + wait:
            raise RuntimeError('no snapshot %d s after the push: %s' % (wait, ', '.join(missing)))
        time.sleep(0.2)


def one(path, api, conn, settings, groupid, parameters, roots, scratch, resends):
    """The masked fingerprint of one walk after one C run."""
    name = corpus.host_name(path)
    ip = corpus.batch_addresses([path])[name]
    db.wait_no_run(conn, timeout=db.RUN_WAIT_SECONDS)
    db.reset_topo(conn)
    try:
        corpus.check_walk_hosts(conn, [ip], [name])
        values = {k: v for k, v in step_values(path, parameters, roots, scratch).items() if k not in NOT_PUSHED.get(name, ())}
        hostid = make_host(api, name, ip, groupid)
        subprocess.run([SERVER, '-c', SERVER_CONF, '-R', 'config_cache_reload'], capture_output=True, timeout=60)
        clock = int(time.time())
        push(name, values, clock)
        wait_snapshots(conn, hostid, name, values, clock, resends)
        runner.run_ingest(settings, keep_stopped=True)
        conn.commit()
        return expected_check.current_fingerprint()
    finally:
        corpus.delete_hosts(api, [name], lambda *a: None, settings.get('adopt') or ())


def main(argv):
    files = argv[argv.index('--files') + 1].split(',') if '--files' in argv else None
    if '--core' in argv:
        files = list(c1.core_list())
    save = argv[argv.index('--save') + 1] if '--save' in argv else None
    if not os.environ.get('ZBX_TOKEN'):
        print('ZBX_TOKEN is not set')
        return 2
    settings = model.load_lab(c1.STAND_FILE).settings
    api = zbx.Api(settings['zabbix']['url'])
    conn = db.connect(settings)
    paths = corpus.corpus_files(corpus.CORPUS_DEFAULT)
    if files:
        paths = [p for p in paths if corpus.host_name(p) in files]
    if not paths:
        print('no walk files')
        return 2
    group = settings['zabbix']['group']
    groupid = api.call('hostgroup.get', {'filter': {'name': [group]}})[0]['groupid']
    parameters, roots = rows_check.step_parameters(), rows_check.walk_roots()
    corpus.check_plan_hosts(conn, [[p] for p in paths])
    if save:
        os.makedirs(save, exist_ok=True)
    t0 = time.time()
    bad = 0
    resends = {}
    with tempfile.TemporaryDirectory() as scratch, expected_check.runs_stopped():
        try:
            for i, path in enumerate(paths, 1):
                name = corpus.host_name(path)
                t = time.time()
                try:
                    fp = one(path, api, conn, settings, groupid, parameters, roots, scratch, resends)
                    if save:
                        expected_check.store(os.path.join(save, name), fp)
                    lines = expected_check.differences(expected_check.load(expected_check.path_of('corpus', name)), fp)
                except Exception as exc:      # the walk is reported and the next one runs
                    lines = ['failed: %s: %s' % (type(exc).__name__, str(exc)[:500])]
                bad += 1 if lines else 0
                print('[%d/%d] %s: %s %.1f s' % (i, len(paths), name, 'DIFFERENT' if lines else 'equal', time.time() - t), flush=True)
                for line in lines[:20]:
                    print('   ', line)
        finally:
            db.reset_topo(conn)
    print('values sent again because they left no snapshot: %d in %d of %d walks%s' % (sum(resends.values()), len(resends), len(paths), ''.join('; %s %d' % r for r in sorted(resends.items()))))
    print('%d of %d equal, %.0f s' % (len(paths) - bad, len(paths), time.time() - t0))
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
