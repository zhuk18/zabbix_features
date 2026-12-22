"""The scenarios the panel offers (task 237 part 3): read from the files `scenarios/*.yaml` and `stands/*/scenarios/*.yaml`, each with its stand and lab file."""
import glob
import os
import re

import yaml


def discover(lab_dir):
    out = []
    patterns = [(os.path.join(lab_dir, 'scenarios', '*.yaml'), None)] + [(p, os.path.dirname(os.path.dirname(p))) for p in [os.path.join(lab_dir, 'stands', '*', 'scenarios', '*.yaml')]]
    for pattern, _ in patterns:
        for path in sorted(glob.glob(pattern)):
            try:
                with open(path) as f:
                    data = yaml.safe_load(f) or {}
            except (OSError, yaml.YAMLError):
                continue
            if not isinstance(data, dict) or not data.get('id'):
                continue
            stand_dir = os.path.dirname(os.path.dirname(path)) if os.sep + 'stands' + os.sep in path else None
            base = data.get('base')
            lab_file = None
            if stand_dir and base:
                candidate = os.path.join(stand_dir, base)
                lab_file = candidate if os.path.exists(candidate) else None
            elif stand_dir:
                files = glob.glob(os.path.join(stand_dir, 'lab-*.yaml'))
                lab_file = files[0] if files else None
            out.append({'id': str(data['id']), 'title': str(data.get('title') or ''), 'stand': os.path.basename(stand_dir) if stand_dir else 'lab', 'lab_file': lab_file,
                        'steps': len(data.get('steps') or []), 'needs_shell': needs_shell(stand_dir)})
    return sorted(out, key=lambda s: (s['stand'] != 'lab', s['stand'], natural(s['id'])))


def natural(text):
    return [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', text)]


def needs_shell(stand_dir):
    """A stand whose data is built by a script of its `tools/` directory (and not built yet): the command the person runs in a shell, else None."""
    if not stand_dir or not os.path.isdir(os.path.join(stand_dir, 'tools')):
        return None
    if os.path.exists(os.path.join(stand_dir, 'data', 'manifest.json')):
        return None
    try:
        with open(os.path.join(stand_dir, 'README.md')) as f:
            m = re.search(r'python3 (tools/\S+\.py)', f.read())
    except OSError:
        m = None
    if not m:
        return None
    return 'cd database/topology/lab/stands/%s && python3 %s' % (os.path.basename(stand_dir), m.group(1))
