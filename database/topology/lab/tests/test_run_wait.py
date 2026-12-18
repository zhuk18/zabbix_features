"""runner.run_ingest (server/033): the run of the runner is found while a newer request waits."""
from labsim import db, runner, zbx


class FakeConn:
    def close(self):
        pass


def run_with(after):
    """run_ingest against an API that answers `before` until the request and `after` from then on."""
    before = {'status': '3', 'started_at': '100', 'finished_at': '101', 'started_reason': 'timer', 'error': ''}
    requested = []

    class FakeApi:
        def __init__(self, url):
            pass

        def call(self, method, params):
            if method == 'topologyrun.request':
                requested.append(1)
                return {}
            return dict(after) if requested else dict(before)

    saved = zbx.Api, db.connect, db.run_row
    zbx.Api, db.connect, db.run_row = FakeApi, lambda settings: FakeConn(), lambda conn: {'run_id': 'r'}
    try:
        return runner.run_ingest({'zabbix': {'url': ''}}, timeout=2)
    finally:
        zbx.Api, db.connect, db.run_row = saved


def answer(error=''):
    return {'status': '1', 'started_at': '200', 'finished_at': '9999999999', 'started_reason': 'user', 'error': error}


def test_done_with_a_request_waiting(tmp_path):
    record = run_with(answer())
    assert record['status'] == 'done' and record['started_at'] == 200


def test_failed_with_a_request_waiting(tmp_path):
    try:
        run_with(answer('boom'))
    except runner.LabError as e:
        assert 'status 1: boom' in str(e)
    else:
        raise AssertionError('no error')
