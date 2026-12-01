"""Forge adapter for the Supervisor (decision 0010): the few calls it needs on a pull request. Standard library only.

`Forge` is the interface: `pr`, `changed_files`, `checks`, `reviews` (all read-only) and `merge(pr, sha, method)`.
It has NO push, commit or branch-write method on purpose: the Supervisor can read and merge a pull request at an exact
head SHA, and nothing else. `GithubForge` implements it over `urllib` with the token from
`AUTO_SUPERVISOR_GITHUB_TOKEN`; the token is only ever put in the Authorization header, never in a log line, an error
message or an exception. The opener is injectable (`opener(request, timeout) -> response`) so tests use a recording fake.
`FakeForge` for tests lives in `tests/auto_runner/fake_forge.py`.
"""
import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from urllib.parse import quote

log = logging.getLogger('autoforge')

TOKEN_ENV = 'AUTO_SUPERVISOR_GITHUB_TOKEN'
API = 'https://api.github.com'
MERGE_METHODS = ('merge', 'squash', 'rebase')
MAX_PAGES = 10


class ForgeError(Exception):
    """A forge call failed. `status` is the HTTP status (0 when none). The message never holds the token."""

    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class Forge:
    """What the Supervisor may do on a forge. Read-only except `merge` and `delete_branch` (a merged runner branch only,
    T-36 Y9); there is deliberately no way to write a branch."""

    def pr(self, number):
        """-> {number, state, draft, merged, head_sha, base, head_ref, url, author}"""
        raise NotImplementedError

    def changed_files(self, number):
        """-> list of changed file paths"""
        raise NotImplementedError

    def checks(self, number):
        """-> list of {name, state} for the PR head, state one of success, failure, pending"""
        raise NotImplementedError

    def base_checks(self, branch):
        """-> list of {name, state} for the head of branch `branch` (CI on the base), same shape as `checks`"""
        raise NotImplementedError

    def reviews(self, number):
        """-> list of {user, state, commit_id} (state: APPROVED, CHANGES_REQUESTED, COMMENTED, ...)"""
        raise NotImplementedError

    def merge(self, pr, sha, method):
        """Merge pull request `pr` only if its head is still `sha`. -> {merged: bool, sha}. Raises ForgeError if refused."""
        raise NotImplementedError

    def login(self):
        """-> the login the forge token acts as (the identity that merges), or None when unknown. Read-only."""
        return None

    def delete_branch(self, branch):
        """Delete branch `branch` (T-36, Y9; the merge step calls it for a merged runner branch only). -> {deleted: bool,
        gone: bool}: `gone` when it was already deleted (a 404 or 422 counts as done). Raises ForgeError otherwise."""
        raise NotImplementedError


def _check_state(run):
    if run.get('status') != 'completed':
        return 'pending'
    return 'success' if run.get('conclusion') in ('success', 'neutral', 'skipped') else 'failure'


class GithubForge(Forge):
    def __init__(self, repo, token=None, opener=None, api=API, timeout=30):
        self.repo = repo
        self._token = token if token is not None else os.environ.get(TOKEN_ENV, '')
        self._open = opener or urllib.request.urlopen
        self.api = api.rstrip('/')
        self.timeout = timeout

    def __repr__(self):
        return f'GithubForge({self.repo!r})'

    def _call(self, method, path, body=None):
        if not self._token:
            raise ForgeError(f'{TOKEN_ENV} is not set')
        data = json.dumps(body).encode() if body is not None else None
        headers = {
            'Authorization': 'Bearer ' + self._token,
            'Accept': 'application/vnd.github+json',
            'X-GitHub-Api-Version': '2022-11-28',
            'User-Agent': 'auto-runner-supervisor',
        }
        if data is not None:
            headers['Content-Type'] = 'application/json'
        req = urllib.request.Request(self.api + path, data=data, method=method, headers=headers)
        try:
            with self._open(req, timeout=self.timeout) as resp:
                status, raw = getattr(resp, 'status', 200), resp.read()
        except urllib.error.HTTPError as e:
            log.warning('%s %s -> %s', method, path, e.code)
            raise ForgeError(f'{method} {path} failed with HTTP {e.code}', e.code) from None
        except (urllib.error.URLError, OSError) as e:
            log.warning('%s %s -> network error', method, path)
            raise ForgeError(f'{method} {path} failed: {type(e).__name__}') from None
        log.info('%s %s -> %s', method, path, status)
        try:
            return json.loads(raw) if raw else None
        except ValueError:
            raise ForgeError(f'{method} {path} returned invalid JSON', status) from None

    def _pages(self, path):
        sep = '&' if '?' in path else '?'
        out = []
        for page in range(1, MAX_PAGES + 1):
            chunk = self._call('GET', f'{path}{sep}per_page=100&page={page}')
            if isinstance(chunk, dict):  # check-runs wraps its list
                chunk = chunk.get('check_runs', [])
            chunk = chunk or []
            out.extend(chunk)
            if len(chunk) < 100:
                break
        return out

    def pr(self, number):
        d = self._call('GET', f'/repos/{self.repo}/pulls/{int(number)}')
        return {'number': d['number'], 'state': d['state'], 'draft': bool(d.get('draft')),
                'merged': bool(d.get('merged')), 'head_sha': d['head']['sha'], 'base': d['base']['ref'],
                'head_ref': d['head']['ref'], 'url': d.get('html_url', ''),
                'author': (d.get('user') or {}).get('login', '')}

    def changed_files(self, number):
        return [f['filename'] for f in self._pages(f'/repos/{self.repo}/pulls/{int(number)}/files')]

    def login(self):
        if not self._token:
            return None
        try:
            return (self._call('GET', '/user') or {}).get('login') or None
        except ForgeError:
            return None

    def checks(self, number):
        sha = self.pr(number)['head_sha']
        runs = self._pages(f'/repos/{self.repo}/commits/{sha}/check-runs')
        return [{'name': r.get('name', ''), 'state': _check_state(r)} for r in runs]

    def base_checks(self, branch):
        runs = self._pages(f'/repos/{self.repo}/commits/{quote(branch, safe="")}/check-runs')
        return [{'name': r.get('name', ''), 'state': _check_state(r)} for r in runs]

    def reviews(self, number):
        return [{'user': (r.get('user') or {}).get('login', ''), 'state': r.get('state', ''),
                 'commit_id': r.get('commit_id', '')}
                for r in self._pages(f'/repos/{self.repo}/pulls/{int(number)}/reviews')]

    def delete_branch(self, branch):
        try:
            self._call('DELETE', f'/repos/{self.repo}/git/refs/heads/{quote(branch, safe="/")}')
        except ForgeError as e:
            if e.status in (404, 422):                      # already gone (GitHub answers 422 for a missing ref)
                return {'deleted': False, 'gone': True}
            raise
        return {'deleted': True, 'gone': False}

    def merge(self, pr, sha, method):
        if method not in MERGE_METHODS:
            raise ForgeError(f'unknown merge method {method!r}')
        d = self._call('PUT', f'/repos/{self.repo}/pulls/{int(pr)}/merge', {'sha': sha, 'merge_method': method}) or {}
        return {'merged': bool(d.get('merged')), 'sha': d.get('sha', '')}


# ---------- Bitbucket Cloud (central task T-40) ----------

BITBUCKET_API = 'https://api.bitbucket.org/2.0'
BITBUCKET_USER_ENV = 'AUTO_RUNNER_BITBUCKET_USER'
BITBUCKET_PASSWORD_ENV = 'AUTO_RUNNER_BITBUCKET_PASSWORD'        # an app password or an API token
BITBUCKET_TOKEN_ENV = 'AUTO_RUNNER_BITBUCKET_TOKEN'              # a repository, project or workspace access token
BITBUCKET_STRATEGIES = {'merge': 'merge_commit', 'squash': 'squash', 'rebase': 'rebase_merge'}
_BB_CHECK = {'SUCCESSFUL': 'success', 'FAILED': 'failure', 'STOPPED': 'failure', 'INPROGRESS': 'pending'}
_BB_REVIEW = {'approved': 'APPROVED', 'changes_requested': 'CHANGES_REQUESTED'}


def forge_for(url):
    """The forge a remote URL belongs to -> ("github", "owner/repo"), ("bitbucket", "workspace/repo") or (None, None).
    Read from `autocentral.repo_key`, so https, ssh and scp forms all count; only github.com and bitbucket.org."""
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location('autorunner_central_forge', Path(__file__).resolve().parent / 'autocentral.py')
    ac = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ac)
    key = ac.repo_key(url or '')
    host, _, path = (key or '').partition('/')
    if not key or path.count('/') != 1:
        return None, None
    if host == 'github.com':
        return 'github', path
    if host == 'bitbucket.org':
        return 'bitbucket', path
    return None, None


def bitbucket_credentials(env=None):
    """-> ("basic", "user:password") from AUTO_RUNNER_BITBUCKET_USER and _PASSWORD, else ("bearer", token) from
    AUTO_RUNNER_BITBUCKET_TOKEN, else (None, None). Never printed."""
    env = os.environ if env is None else env
    user, password = (env.get(BITBUCKET_USER_ENV) or '').strip(), (env.get(BITBUCKET_PASSWORD_ENV) or '').strip()
    if user and password:
        return 'basic', f'{user}:{password}'
    token = (env.get(BITBUCKET_TOKEN_ENV) or '').strip()
    return ('bearer', token) if token else (None, None)


class BitbucketForge(Forge):
    """The Forge on Bitbucket Cloud's REST API 2.0, plus the pull request calls the runner needs (`open_pr`,
    `find_open_pr`, `update_pr`). `path` is `workspace/repo`. Credentials as `bitbucket_credentials`; they only ever go
    in the Authorization header. Bitbucket's merge takes no head SHA, so `merge` re-reads the pull request first and
    refuses (409) when its head is not the one the gate checked."""

    def __init__(self, path, env=None, opener=None, api=BITBUCKET_API, timeout=30):
        self.repo = path
        self._kind, self._secret = bitbucket_credentials(env)
        self._open = opener or urllib.request.urlopen
        self.api = api.rstrip('/')
        self.timeout = timeout

    def __repr__(self):
        return f'BitbucketForge({self.repo!r})'

    def _base(self):
        ws, _, slug = self.repo.partition('/')
        return f'/repositories/{quote(ws, safe="")}/{quote(slug, safe="")}'

    def _call(self, method, path, body=None, absolute=False):
        if not self._secret:
            raise ForgeError(f'no Bitbucket credentials: set {BITBUCKET_USER_ENV} and {BITBUCKET_PASSWORD_ENV} '
                             f'(an app password or API token), or {BITBUCKET_TOKEN_ENV} (an access token)')
        import base64
        auth = ('Basic ' + base64.b64encode(self._secret.encode('utf-8')).decode('ascii') if self._kind == 'basic'
                else 'Bearer ' + self._secret)
        data = json.dumps(body).encode() if body is not None else None
        headers = {'Authorization': auth, 'Accept': 'application/json', 'User-Agent': 'auto-runner'}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        url = path if absolute else self.api + path
        shown = url[len(self.api):] if url.startswith(self.api) else urllib.parse.urlsplit(url).path
        req = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with self._open(req, timeout=self.timeout) as resp:
                status, raw = getattr(resp, 'status', 200), resp.read()
        except urllib.error.HTTPError as e:
            log.warning('%s %s -> %s', method, shown, e.code)
            raise ForgeError(f'{method} {shown} failed with HTTP {e.code}', e.code) from None
        except (urllib.error.URLError, OSError) as e:
            log.warning('%s %s -> network error', method, shown)
            raise ForgeError(f'{method} {shown} failed: {type(e).__name__}') from None
        try:
            return status, (json.loads(raw) if raw else None)
        except ValueError:
            raise ForgeError(f'{method} {shown} returned invalid JSON', status) from None

    def _get(self, path):
        return self._call('GET', path)[1] or {}

    def _values(self, path):
        out, url, absolute = [], path, False
        for _ in range(MAX_PAGES):
            page = self._call('GET', url, absolute=absolute)[1] or {}
            out.extend(page.get('values') or [])
            nxt = page.get('next')
            if not nxt:
                break
            url, absolute = nxt, True
        return out

    def _pr(self, number):
        return self._get(f'{self._base()}/pullrequests/{int(number)}')

    def pr(self, number):
        d = self._pr(number)
        state = d.get('state', '')
        return {'number': d.get('id', int(number)), 'state': 'open' if state == 'OPEN' else 'closed',
                'draft': bool(d.get('draft')), 'merged': state == 'MERGED',
                'head_sha': ((d.get('source') or {}).get('commit') or {}).get('hash', ''),
                'base': ((d.get('destination') or {}).get('branch') or {}).get('name', ''),
                'head_ref': ((d.get('source') or {}).get('branch') or {}).get('name', ''),
                'url': ((d.get('links') or {}).get('html') or {}).get('href', ''),
                'author': (d.get('author') or {}).get('nickname') or (d.get('author') or {}).get('display_name', '')}

    def changed_files(self, number):
        out = []
        for v in self._values(f'{self._base()}/pullrequests/{int(number)}/diffstat'):
            path = ((v.get('new') or {}).get('path')) or ((v.get('old') or {}).get('path'))
            if path:
                out.append(path)
        return out

    @staticmethod
    def _states(values):
        return [{'name': v.get('name') or v.get('key', ''), 'state': _BB_CHECK.get(v.get('state'), 'pending')}
                for v in values]

    def checks(self, number):
        return self._states(self._values(f'{self._base()}/pullrequests/{int(number)}/statuses'))

    def base_checks(self, branch):
        head = ((self._get(f'{self._base()}/refs/branches/{quote(branch, safe="")}').get('target')) or {}).get('hash')
        if not head:
            return []
        return self._states(self._values(f'{self._base()}/commit/{quote(head, safe="")}/statuses'))

    def reviews(self, number):
        d = self._pr(number)
        head = ((d.get('source') or {}).get('commit') or {}).get('hash', '')
        out = []
        for p in d.get('participants') or []:
            state = _BB_REVIEW.get(p.get('state')) or ('APPROVED' if p.get('approved') else None)
            if state:
                user = p.get('user') or {}
                out.append({'user': user.get('nickname') or user.get('display_name', ''), 'state': state,
                            'commit_id': head})
        return out

    def merge(self, pr, sha, method):
        if method not in BITBUCKET_STRATEGIES:
            raise ForgeError(f'unknown merge method {method!r}')
        head = self.pr(pr)['head_sha']
        if not head or not sha or not (head.startswith(sha) or sha.startswith(head)):
            raise ForgeError(f'the head of pull request {pr} moved (now {head[:12]}); not merged', 409)
        status, d = self._call('POST', f'{self._base()}/pullrequests/{int(pr)}/merge',
                               {'type': 'pullrequest', 'merge_strategy': BITBUCKET_STRATEGIES[method],
                                'close_source_branch': False})
        d = d or {}
        merged = status == 202 or d.get('state') == 'MERGED'
        return {'merged': merged, 'sha': ((d.get('merge_commit') or {}).get('hash')) or ''}

    def delete_branch(self, branch):
        try:
            self._call('DELETE', f'{self._base()}/refs/branches/{quote(branch, safe="")}')
        except ForgeError as e:
            if e.status == 404:
                return {'deleted': False, 'gone': True}
            raise
        return {'deleted': True, 'gone': False}

    def login(self):
        if not self._secret:
            return None
        try:
            d = self._get('/user')
        except ForgeError:
            return None
        return d.get('nickname') or d.get('username') or None

    # ---- the runner's pull request calls ----

    def open_pr(self, head, base, title, description, draft=False):
        """Open a pull request from `head` into `base` -> {number, url}."""
        _status, d = self._call('POST', f'{self._base()}/pullrequests', {
            'title': title, 'description': description, 'draft': bool(draft), 'close_source_branch': False,
            'source': {'branch': {'name': head}}, 'destination': {'branch': {'name': base}}})
        d = d or {}
        return {'number': d.get('id'), 'url': ((d.get('links') or {}).get('html') or {}).get('href', '')}

    def find_open_pr(self, head):
        """The open pull request from branch `head` -> {number, url, draft}, or None."""
        q = quote(f'source.branch.name="{head}" AND state="OPEN"', safe='')
        for d in self._values(f'{self._base()}/pullrequests?q={q}'):
            return {'number': d.get('id'), 'url': ((d.get('links') or {}).get('html') or {}).get('href', ''),
                    'draft': bool(d.get('draft'))}
        return None

    def update_pr(self, number, title, description, draft):
        """Give pull request `number` this title and description, and set its draft state -> {number, url}."""
        _status, d = self._call('PUT', f'{self._base()}/pullrequests/{int(number)}',
                                {'title': title, 'description': description, 'draft': bool(draft)})
        d = d or {}
        return {'number': d.get('id', number), 'url': ((d.get('links') or {}).get('html') or {}).get('href', '')}
