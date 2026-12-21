"""The owner lock of the lab (task 236). Part 1 reads it; part 2 takes and releases it."""
import json
import os

from . import ctl


def lock_path(run_dir=None):
    return os.path.join(run_dir or ctl.RUN_DIR, 'lock.json')


def read(run_dir=None):
    """The lock as a dict (owner, note, since, pid, implicit), or None when nobody holds it."""
    try:
        with open(lock_path(run_dir)) as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and 'owner' in data else None
