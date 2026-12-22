"""The owner lock of the lab (task 236).

The lab has at most one owner. The owner is `LABSIM_OWNER` from the environment, else `<user>@<host>`. The lock is the file run/lock.json (owner, note, since, pid of the taker, implicit), written
atomically (a temporary file linked into place: two takers never both win). Every command that changes the lab or Zabbix takes it for its own duration when nobody holds it, and refuses with exit 3
when another owner holds it. `labsim lock take` holds it until `lock release` (never cleared by itself: a person may be looking at a `show`); `lock break --reason` removes another owner's lock and
appends a line to run/lock.log. A lock that a command took by itself (implicit) and whose taker is dead is cleared by the next command.
"""
import contextlib
import getpass
import json
import os
import signal
import socket
import time

from . import ctl
from .model import LabError

EXIT_HELD = 3
EXIT_MINE = 10       # `lock take --if-needed`: the lock was yours already, nothing was taken

# the commands that change the lab or Zabbix (the final list is in the lab README); the others never check the lock
MUTATING = ('up', 'down', 'show', 'step', 'fault', 'provision', 'run', 'restore', 'remove', 'lock-take')


class LockHeld(LabError):
    """Another owner holds the lock (exit 3)."""


def lock_path(run_dir=None):
    return os.path.join(run_dir or ctl.RUN_DIR, 'lock.json')


def log_path(run_dir=None):
    return os.path.join(run_dir or ctl.RUN_DIR, 'lock.log')


def owner():
    return os.environ.get('LABSIM_OWNER') or '%s@%s' % (getpass.getuser(), socket.gethostname())


def read(run_dir=None):
    """The lock as a dict (owner, note, since, pid, implicit), or None when nobody holds it."""
    try:
        with open(lock_path(run_dir)) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and 'owner' in data else None


def held_message(held):
    since = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(held.get('since', 0)))
    return 'the lab is held by %s since %s: %s' % (held['owner'], since, held.get('note') or '(no note)')


def _write_new(data, run_dir=None):
    """Create the lock file with these contents, atomically. False when it exists."""
    path = lock_path(run_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = '%s.%d.tmp' % (path, os.getpid())
    with open(tmp, 'w') as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.link(tmp, path)
        return True
    except FileExistsError:
        return False
    finally:
        os.unlink(tmp)


def _remove(run_dir=None):
    try:
        os.unlink(lock_path(run_dir))
    except FileNotFoundError:
        pass


def _stale(held):
    """An implicit lock whose taker is dead."""
    return bool(held.get('implicit')) and not ctl.alive(int(held.get('pid') or 0))


def _entry(note, implicit):
    return {'owner': owner(), 'note': note, 'since': int(time.time()), 'pid': os.getpid(), 'implicit': implicit}


def take(note='', run_dir=None, if_needed=False):
    """`lock take`: hold the lab until `lock release`. The same owner: the note is replaced and the time kept; with `if_needed` the lock of the same owner is left as it is and None is returned (a script
    that finds the lock held by its caller does not release it at its end)."""
    for _ in range(3):
        held = read(run_dir)
        if held and _stale(held):
            _remove(run_dir)
            held = None
        if held:
            if held['owner'] != owner():
                raise LockHeld(held_message(held))
            if if_needed:
                return None
            held['note'] = note or held.get('note') or ''
            held['implicit'] = False
            held['pid'] = os.getpid()
            _remove(run_dir)
            _write_new(held, run_dir)
            return held
        entry = _entry(note, False)
        if _write_new(entry, run_dir):
            return entry
    raise LabError('could not take the lock (it changes under us)')


def release(run_dir=None):
    """`lock release`: the owner's own lock. Returns the lock that was held, or None when there was none."""
    held = read(run_dir)
    if held is None:
        return None
    if held['owner'] != owner():
        raise LockHeld(held_message(held) + ' (not yours; `lock break --reason` removes it)')
    _remove(run_dir)
    return held


def break_lock(reason, run_dir=None):
    """`lock break --reason TEXT`: remove the lock of another owner and append a line to run/lock.log. Returns the lock that was removed, or None."""
    if not reason or not reason.strip():
        raise LabError('lock break needs --reason TEXT')
    held = read(run_dir)
    if held is None:
        return None
    os.makedirs(os.path.dirname(log_path(run_dir)), exist_ok=True)
    with open(log_path(run_dir), 'a') as f:
        f.write('%s\t%s\tbroke the lock of %s (taken %s, note: %s)\t%s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), owner(), held['owner'],
                                                                         time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(held.get('since', 0))), held.get('note') or '', reason.strip()))
    _remove(run_dir)
    return held


@contextlib.contextmanager
def guard(run_dir=None):
    """The lock for the duration of a command that changes the lab. Another owner holds it: LockHeld. The same owner holds it (taken by `lock take` or by a command that is running): nothing is taken
    and nothing is released. Nobody holds it: it is taken here and released at the end, also on an error, on SIGINT and on SIGTERM."""
    entry = None
    for _ in range(3):
        held = read(run_dir)
        if held and _stale(held):
            _remove(run_dir)
            held = None
        if held:
            if held['owner'] != owner():
                raise LockHeld(held_message(held))
            break
        candidate = _entry('', True)
        if _write_new(candidate, run_dir):
            entry = candidate
            break
    else:
        raise LabError('could not take the lock (it changes under us)')
    previous = signal.signal(signal.SIGTERM, lambda signum, frame: (_ for _ in ()).throw(SystemExit(128 + signum))) if entry else None
    try:
        yield entry
    finally:
        if entry:
            signal.signal(signal.SIGTERM, previous)
            held = read(run_dir)
            if held and held.get('pid') == entry['pid'] and held.get('since') == entry['since']:
                _remove(run_dir)
