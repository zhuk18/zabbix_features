"""Jobs of the panel (task 237 part 1): one `labsim` command at a time, in its own session, its output straight into run/panel/jobs/<id>.log.

The job is a small `sh` wrapper (session leader, its pid is the job's pid) that runs the command and writes the exit code to <id>.exit, so the job, its log and its real exit code survive a restart of the
panel. After a restart a job whose pid is alive is shown as running. The token is in the environment of the child only: it is not in the command line, in <id>.json or (masked at the end of the job and
on every display) in the log.
"""
import json
import os
import signal
import subprocess
import threading
import time

MASK = '***'
STOP_GRACE = 30           # seconds between SIGINT and SIGTERM


def mask(text, secrets):
    for secret in secrets:
        if secret:
            text = text.replace(secret, MASK)
    return text


def alive(pid):
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open('/proc/%d/stat' % pid) as f:
            return f.read().rsplit(')', 1)[1].split()[0] != 'Z'
    except OSError:
        return False


class Busy(Exception):
    """A job is running."""


class Jobs:
    def __init__(self, directory, secrets=(), stop_grace=STOP_GRACE):
        self.dir = directory
        self.secrets = tuple(s for s in secrets if s)
        self.stop_grace = stop_grace
        self.mutex = threading.Lock()
        self.children = {}
        os.makedirs(self.dir, exist_ok=True)

    def _path(self, job_id, ext):
        return os.path.join(self.dir, '%s.%s' % (job_id, ext))

    def _next_id(self):
        base = time.strftime('%Y%m%d-%H%M%S')
        n = 0
        while True:
            job_id = base if n == 0 else '%s-%d' % (base, n)
            if not os.path.exists(self._path(job_id, 'json')):
                return job_id
            n += 1

    def _read(self, job_id):
        try:
            with open(self._path(job_id, 'json')) as f:
                job = json.load(f)
        except (OSError, ValueError):
            return None
        return self._state(job)

    def _state(self, job):
        """The job with its state: running (the pid is alive and no exit code was written), or finished with the exit code (None when the wrapper was killed before it could write it)."""
        exit_path = self._path(job['id'], 'exit')
        if os.path.exists(exit_path):
            try:
                with open(exit_path) as f:
                    job['exit'] = int(f.read().strip())
            except (OSError, ValueError):
                job['exit'] = None
            job['running'] = False
            job['end'] = int(os.path.getmtime(exit_path))
        elif alive(job.get('pid')):
            job['running'] = True
            job['exit'] = None
            job['end'] = None
        else:
            job['running'] = False
            job['exit'] = None
            job['end'] = job.get('end') or int(os.path.getmtime(self._path(job['id'], 'json')))
        return job

    def list(self, limit=30):
        ids = sorted((n[:-5] for n in os.listdir(self.dir) if n.endswith('.json')), reverse=True)
        out = []
        for job_id in ids[:limit]:
            job = self._read(job_id)
            if job:
                out.append(job)
        return out

    def running(self):
        for job in self.list(limit=10):
            if job['running']:
                return job
        return None

    def get(self, job_id):
        return self._read(job_id) if job_id and all(c.isalnum() or c in '-' for c in job_id) else None

    def start(self, argv, owner, cwd, env, title=None):
        """Start one job. Busy when another is running."""
        with self.mutex:
            current = self.running()
            if current:
                raise Busy('job %s is running: %s' % (current['id'], current['title']))
            job_id = self._next_id()
            log = open(self._path(job_id, 'log'), 'wb')
            exit_path = self._path(job_id, 'exit')
            wrapper = ['sh', '-c', 'trap : INT TERM; "$@"; rc=$?; echo $rc > "$0.tmp" && mv "$0.tmp" "$0"; exit $rc', exit_path] + list(argv)
            child_env = dict(env)
            child_env['LABSIM_OWNER'] = owner
            proc = subprocess.Popen(wrapper, cwd=cwd, env=child_env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            log.close()
            job = {'id': job_id, 'title': title or ' '.join(argv), 'command': list(argv), 'owner': owner, 'start': int(time.time()), 'pid': proc.pid}
            tmp = self._path(job_id, 'json') + '.tmp'
            with open(tmp, 'w') as f:
                json.dump(job, f)
            os.replace(tmp, self._path(job_id, 'json'))
            self.children[job_id] = proc
            threading.Thread(target=self._reap, args=(job_id, proc), daemon=True).start()
            return self._state(job)

    def _reap(self, job_id, proc):
        proc.wait()
        self.children.pop(job_id, None)
        self.mask_log(job_id)

    def mask_log(self, job_id):
        """Replace the token in the stored log (labsim does not print it; this is the guarantee)."""
        path = self._path(job_id, 'log')
        try:
            with open(path, 'rb') as f:
                data = f.read()
        except OSError:
            return
        text = data.decode('utf-8', 'replace')
        masked = mask(text, self.secrets)
        if masked != text:
            with open(path, 'w') as f:
                f.write(masked)

    def log(self, job_id, tail=None):
        """The log, masked. `tail`: the last n lines."""
        try:
            with open(self._path(job_id, 'log'), 'rb') as f:
                text = f.read().decode('utf-8', 'replace')
        except OSError:
            return ''
        text = mask(text, self.secrets)
        if tail:
            text = '\n'.join(text.split('\n')[-tail:])
        return text

    def stop(self, job_id):
        """SIGINT to the job's process group (labsim restores what a run changed), SIGTERM after the grace time. Returns False when the job is not running."""
        job = self._read(job_id)
        if not job or not job['running']:
            return False
        pgid = job['pid']
        try:
            os.killpg(pgid, signal.SIGINT)
        except OSError:
            return False

        def escalate():
            deadline = time.time() + self.stop_grace
            while time.time() < deadline:
                if not alive(pgid) or os.path.exists(self._path(job_id, 'exit')):
                    return
                time.sleep(0.5)
            try:
                os.killpg(pgid, signal.SIGTERM)
            except OSError:
                pass
        threading.Thread(target=escalate, daemon=True).start()
        return True
