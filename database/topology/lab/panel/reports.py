"""The reports of the panel (task 237 part 4): reports/*.json as a list, one as a readable page, and a compare of two through `labsim compare-reports` (a job of the panel)."""
import json
import os


def pass_or_fail(report):
    """The verdict of `runner.exit_code`: a step with an error, or an assertion with result `fail`, is a fail."""
    for step in report.get('steps') or []:
        if step.get('errors'):
            return 'fail'
        if any(a.get('result') == 'fail' for a in step.get('assertions') or []):
            return 'fail'
    return 'pass'


def listing(directory):
    rows = []
    try:
        names = [n for n in os.listdir(directory) if n.endswith('.json')]
    except OSError:
        return rows
    for name in names:
        path = os.path.join(directory, name)
        row = {'name': name, 'mtime': int(os.path.getmtime(path)), 'size': os.path.getsize(path), 'scenario': None, 'verdict': None}
        try:
            with open(path) as f:
                data = json.load(f)
            if isinstance(data, dict) and 'steps' in data and isinstance(data['steps'], list) and data['steps'] and isinstance(data['steps'][0], dict) and 'assertions' in data['steps'][0]:
                row['scenario'] = data.get('scenario')
                row['verdict'] = pass_or_fail(data)
        except (OSError, ValueError):
            pass
        rows.append(row)
    rows.sort(key=lambda r: (-r['mtime'], r['name']))
    return rows


def safe_name(directory, name):
    """The path of a report by its file name, or None (no path separators, a .json file that exists)."""
    if not name or os.sep in name or name.startswith('.') or not name.endswith('.json'):
        return None
    path = os.path.join(directory, name)
    return path if os.path.isfile(path) else None


def detail(path):
    """What the page shows: per step the note, the errors, the assertions (failed first), no raw data."""
    with open(path) as f:
        data = json.load(f)
    steps = []
    for step in data.get('steps') or []:
        assertions = step.get('assertions') or []
        steps.append({'step': step.get('step'), 'note': step.get('note') or '', 'errors': step.get('errors') or [],
                      'failed': [a for a in assertions if a.get('result') == 'fail'], 'passed': sum(1 for a in assertions if a.get('result') == 'pass'),
                      'other': sum(1 for a in assertions if a.get('result') not in ('pass', 'fail')), 'total': len(assertions)})
    return {'scenario': data.get('scenario'), 'title': data.get('title'), 'verdict': pass_or_fail(data), 'steps': steps, 'command_line': data.get('command_line')}
