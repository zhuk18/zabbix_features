"""Zabbix API + web session helpers for the characterization (task 143). Tokens and passwords stay in memory; nothing is written to a file."""
import json, os, urllib.request, urllib.parse, http.cookiejar, re, secrets

URL = os.environ.get('ZBX_URL', 'http://localhost/zabbix/ui/api_jsonrpc.php')
BASE = URL.rsplit('/', 1)[0] + '/'


class Api:
    def __init__(self, token):
        self.token = token

    def call(self, method, params=None, token=None):
        req = urllib.request.Request(URL, json.dumps({'jsonrpc': '2.0', 'method': method, 'params': params if params is not None else {}, 'id': 1}).encode(),
                                     {'Content-Type': 'application/json-rpc', 'Authorization': 'Bearer ' + (token or self.token)})
        try:
            answer = json.load(urllib.request.urlopen(req))
        except urllib.error.HTTPError as e:
            answer = json.load(e)
        if 'error' in answer:
            raise RuntimeError('%s: %s' % (method, answer['error'].get('data') or answer['error'].get('message')))
        return answer['result']

    def try_call(self, method, params=None, token=None):
        try:
            return True, self.call(method, params, token)
        except RuntimeError as e:
            return False, str(e)


class Session:
    """A web session of a user (the password is a random throwaway of the lab- user, held in memory)."""
    def __init__(self, name, password):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = None
        self.get('index.php', post={'name': name, 'password': password, 'autologin': '1', 'enter': 'Sign in'})

    def get(self, path, post=None, json_body=None):
        data = None
        headers = {}
        if post is not None:
            data = urllib.parse.urlencode(post).encode()
        if json_body is not None:
            data = json.dumps(json_body).encode()
            headers['Content-Type'] = 'application/json'
        try:
            return self.opener.open(urllib.request.Request(BASE + path, data, headers), timeout=120).read().decode('utf-8', 'replace')
        except urllib.error.HTTPError as e:
            return e.read().decode('utf-8', 'replace')

    def json(self, action, **query):
        q = ''.join('&%s=%s' % (k, urllib.parse.quote(str(v))) for k, v in query.items())
        body = self.get('zabbix.php?action=' + action + q)
        try:
            return json.loads(body)
        except ValueError:
            return {'_not_json': body[:200]}

    def token_of_topology_page(self):
        page = self.get('zabbix.php?action=topology.view')
        m = re.search(r'"_csrf_token"\]?:\s*"([0-9a-f]+)"', page)
        return m.group(1) if m else None

    def post(self, action, body):
        token = self.token_of_topology_page()
        if token is None:
            return {'_no_csrf_token': True}
        raw = self.get('zabbix.php?action=' + action, json_body=dict(body, _csrf_token=token))
        try:
            return json.loads(raw)
        except ValueError:
            return {'_not_json': raw[:200]}


def password():
    return 'Zq9-' + secrets.token_urlsafe(18)
