"""Discovery in topology mode (server/034): a host that a cycle did not probe gets no status event, and "Add host" makes no host for a Device with a no_host record. The C code of the
tree (discovery_server.c, operations.c) is built with every library of the tree and run against the lab database `zabbix`. The fixture rows are its own (subnet 10.215.1.0/24, a rule
that is disabled) and are removed by their ids. It needs a built tree, the database, and a stand in it (R1 up: an observation borrows a row). Skipped without them."""
import os
import shutil
import subprocess

import pytest

from labsim import db, model
from test_topology_targets_db import Fixture, HERE, ROOT

SRC = os.path.join(ROOT, 'src/zabbix_server')
BASE = 9100000000000      # ids of the fixture's discovery rows, far above the ids of the server


def build(exe):
    # linked as the server is: the libraries and flags that src/zabbix_server's Makefile gives the server, with this program in place of server.o; the configuration cache is replaced for the one
    # call that "Add host" makes of it
    if shutil.which('gcc') is None or shutil.which('make') is None or not os.path.exists(os.path.join(SRC, 'Makefile')) or not os.path.exists(os.path.join(SRC, 'zabbix_server')):
        pytest.skip('the tree is not built')
    link = subprocess.run(['make', '-s', '--eval', 'print-link: ; @echo $(zabbix_server_LDFLAGS) $(zabbix_server_LDADD) $(LIBS)', 'print-link'], cwd=SRC, capture_output=True, text=True, check=True).stdout.split()
    obj = exe + '.o'
    cmd = ['gcc', '-Wall', '-I' + os.path.join(ROOT, 'include'), '-I' + os.path.join(ROOT, 'include', 'common'), '-I' + ROOT, '-I/usr/include/libxml2', '-c', '-o', obj,
           os.path.join(HERE, 'c_targets', 'discovery_db_test.c')]
    built = subprocess.run(cmd, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-4000:]
    cmd = ['gcc', '-rdynamic', '-o', exe, obj, '-Wl,--wrap=zbx_dc_get_proxy_groupid', '-Wl,--start-group'] + link + ['-Wl,--end-group']
    built = subprocess.run(cmd, cwd=SRC, capture_output=True, text=True)
    assert built.returncode == 0, built.stderr[-4000:]


class Discovery(Fixture):
    """A disabled discovery rule with one SNMPv2 check and discovered hosts that are up."""

    def __init__(self, conn):
        super().__init__(conn)
        self.druleid, self.dcheckid, self.groupid = BASE + 1, BASE + 2, BASE + 3
        self.clear()
        self.sql("INSERT INTO drules (druleid, name, iprange, status, target_type) VALUES (%s, 'server/034 test', '10.215.1.1-254', 1, 1)", (self.druleid,))
        self.sql("INSERT INTO dchecks (dcheckid, druleid, type, key_, ports) VALUES (%s, %s, 11, '1.3.6.1.2.1.1.1.0', '161')", (self.dcheckid, self.druleid))
        self.sql("INSERT INTO hstgrp (groupid, name, type, uuid) VALUES (%s, 'server/034 test', 0, '')", (self.groupid,))

    def dhost(self, number):
        dhostid, ip = BASE + 10 + number, '10.215.1.%d' % number
        self.sql('INSERT INTO dhosts (dhostid, druleid, status, lastup) VALUES (%s, %s, 0, %s)', (dhostid, self.druleid, self.now - 1000))
        self.sql("INSERT INTO dservices (dserviceid, dhostid, dcheckid, ip, port, status, lastup) VALUES (%s, %s, %s, %s, 161, 0, %s)",
                 (BASE + 100 + number, dhostid, self.dcheckid, ip, self.now - 1000))
        return dhostid, ip

    def mode(self, target_type):
        self.sql('UPDATE drules SET target_type = %s WHERE druleid = %s', (target_type, self.druleid))

    def hosts_of(self, ip):
        return [row[0] for row in self.sql('SELECT h.hostid FROM hosts h JOIN interface i ON i.hostid = h.hostid WHERE i.ip = %s', (ip,))]

    def clear(self):
        for row in self.sql("SELECT h.hostid FROM hosts h JOIN interface i ON i.hostid = h.hostid WHERE i.ip LIKE '10.215.1.%'"):
            self.sql('DELETE FROM interface_snmp WHERE interfaceid IN (SELECT interfaceid FROM interface WHERE hostid = %s)', (row[0],))
            for table in ('interface', 'hosts_groups', 'host_hgset', 'host_rtdata', 'host_template_cache', 'hosts'):
                self.sql('DELETE FROM %s WHERE hostid = %%s' % table, (row[0],))
        self.sql('DELETE FROM dservices WHERE dcheckid = %s', (BASE + 2,))
        for row in self.sql('SELECT hgsetid FROM hgset_group WHERE groupid = %s', (BASE + 3,)):
            for table in ('permission', 'hgset_group', 'hgset'):
                self.sql('DELETE FROM %s WHERE hgsetid = %%s' % table, (row[0],))
        for table, column, value in (('dhosts', 'druleid', BASE + 1), ('dchecks', 'druleid', BASE + 1), ('drules', 'druleid', BASE + 1), ('hstgrp', 'groupid', BASE + 3)):
            self.sql('DELETE FROM %s WHERE %s = %%s' % (table, column), (value,))

    def close(self):
        self.clear()
        super().close()


def connect():
    settings = model.load_lab(None).settings
    try:
        conn = db.connect(settings)
    except Exception as e:      # no database on this machine
        pytest.skip('no lab database: %s' % type(e).__name__)
    conn.autocommit = True
    return settings, conn


def run(exe, settings, *args):
    done = subprocess.run([exe, settings.get('db_user', 'zabbix'), settings['db_socket']] + [str(a) for a in args], capture_output=True, text=True, timeout=60,
                          env=dict(os.environ, TARGETS_DB_PASSWORD=str(settings.get('db_password', ''))))
    assert done.returncode == 0, done.stderr[-2000:]
    return [line.split() for line in done.stdout.splitlines() if line.startswith(('event ', 'hostid '))]


def test_events_only_for_probed(tmp_path):
    exe = str(tmp_path / 'discovery_db_test')
    build(exe)
    settings, conn = connect()
    fixture = Discovery(conn)
    try:
        probed, ip = fixture.dhost(1)
        other, _ = fixture.dhost(2)

        def events(callbacks):
            return sorted(int(word[1]) for word in run(exe, settings, 'events', fixture.druleid, fixture.dcheckid, ip, callbacks))

        assert events('discoverer') == [probed]                     # topology mode: the host that was not probed gets no event
        assert events('server') == [probed, other]                  # what the discovery manager did before
        fixture.mode(0)
        assert events('discoverer') == [probed, other]              # IP range mode: every host of the rule, as before
    finally:
        fixture.close()


def test_add_host_and_no_host(tmp_path):
    exe = str(tmp_path / 'discovery_db_test')
    build(exe)
    settings, conn = connect()
    fixture = Discovery(conn)
    try:
        # two Devices of the fixture of the targets test, at the addresses of two discovered hosts
        marked, marked_ip = fixture.dhost(1)
        free, free_ip = fixture.dhost(2)
        for number, ip in ((1, marked_ip), (2, free_ip)):
            fixture.device(number, 'd034-%d' % number, keys=(('d034:%d' % number, 0),), attrs={'mgmt_ip': ip})
        fixture.no_host('d034:1')

        def add(dhostid):
            return int(run(exe, settings, 'addhost', dhostid, fixture.groupid)[0][1])

        assert add(marked) == 0 and fixture.hosts_of(marked_ip) == []
        assert add(free) != 0 and len(fixture.hosts_of(free_ip)) == 1
        fixture.mode(0)                                             # a rule in IP range mode does not look at the record
        assert add(marked) != 0 and len(fixture.hosts_of(marked_ip)) == 1
    finally:
        fixture.close()
