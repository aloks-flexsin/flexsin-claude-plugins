"""auto-runner plugin: the Bitbucket Cloud client and forge (central task T-40, K1). A recording fake opener stands in
for api.bitbucket.org; nothing reaches the network."""
import base64
import io
import json
import urllib.error

import pytest

from tests.auto_runner import fake_forge  # noqa: F401  (puts bin on the path, as test_autoforge does)
from autoforge import BitbucketForge, ForgeError, bitbucket_credentials, forge_for

ENV = {'AUTO_RUNNER_BITBUCKET_USER': 'alok', 'AUTO_RUNNER_BITBUCKET_PASSWORD': 'APP_SECRET_123'}
BASE = '/repositories/marc/callcenter'


class Resp:
    def __init__(self, body, status=200):
        self.status, self._b = status, (json.dumps(body).encode() if body is not None else b'')

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Opener:
    """Answers by (method, path without the query); a value may be (status, body), a list (one per call) or an error."""

    def __init__(self, routes):
        self.routes, self.calls = routes, []

    def __call__(self, req, timeout=None):
        url = req.full_url
        path = url.split('api.bitbucket.org/2.0', 1)[1] if 'api.bitbucket.org/2.0' in url else url
        self.calls.append((req.get_method(), path, dict(req.header_items()),
                           json.loads(req.data) if req.data else None))
        r = self.routes.get((req.get_method(), path.split('?')[0]))
        if isinstance(r, list):
            r = r.pop(0)
        if isinstance(r, int):
            raise urllib.error.HTTPError(url, r, 'x', {}, io.BytesIO(b''))
        if r is None:
            raise urllib.error.HTTPError(url, 404, 'nf', {}, io.BytesIO(b''))
        status, body = r if isinstance(r, tuple) else (200, r)
        return Resp(body, status)


def forge(routes, env=ENV):
    op = Opener(routes)
    return BitbucketForge('marc/callcenter', env=env, opener=op), op


PR = {'id': 12, 'state': 'OPEN', 'draft': False, 'title': 'feat: x',
      'source': {'branch': {'name': 'alok/a-claude-auto-runner/feat/x'}, 'commit': {'hash': 'abc123def456'}},
      'destination': {'branch': {'name': 'main'}},
      'links': {'html': {'href': 'https://bitbucket.org/marc/callcenter/pull-requests/12'}},
      'author': {'nickname': 'alok'},
      'participants': [{'user': {'nickname': 'rev'}, 'role': 'REVIEWER', 'approved': True, 'state': 'approved'},
                       {'user': {'nickname': 'qa'}, 'role': 'REVIEWER', 'approved': False, 'state': 'changes_requested'},
                       {'user': {'nickname': 'x'}, 'role': 'PARTICIPANT', 'approved': False, 'state': None}]}


def test_forge_for_reads_the_host():
    assert forge_for('git@bitbucket.org:marc/callcenter.git') == ('bitbucket', 'marc/callcenter')
    assert forge_for('https://alok@bitbucket.org/marc/callcenter.git') == ('bitbucket', 'marc/callcenter')
    assert forge_for('ssh://git@bitbucket.org/marc/callcenter') == ('bitbucket', 'marc/callcenter')
    assert forge_for('https://github.com/o/r.git') == ('github', 'o/r')
    assert forge_for('https://gitlab.com/o/r.git') == (None, None)
    assert forge_for('') == (None, None)


def test_credentials_basic_then_bearer():
    assert bitbucket_credentials(ENV) == ('basic', 'alok:APP_SECRET_123')
    assert bitbucket_credentials({'AUTO_RUNNER_BITBUCKET_TOKEN': 'tok'}) == ('bearer', 'tok')
    assert bitbucket_credentials({}) == (None, None)
    f, op = forge({('GET', BASE + '/pullrequests/12'): PR})
    f.pr(12)
    auth = op.calls[0][2]['Authorization']
    assert auth == 'Basic ' + base64.b64encode(b'alok:APP_SECRET_123').decode()
    f2, op2 = forge({('GET', BASE + '/pullrequests/12'): PR}, {'AUTO_RUNNER_BITBUCKET_TOKEN': 'tok'})
    f2.pr(12)
    assert op2.calls[0][2]['Authorization'] == 'Bearer tok'


def test_no_credentials_raises_naming_the_variables():
    f, op = forge({}, {})
    with pytest.raises(ForgeError) as e:
        f.pr(12)
    assert 'AUTO_RUNNER_BITBUCKET_USER' in str(e.value) and op.calls == []


def test_pr_files_checks_and_reviews():
    statuses = {'values': [{'key': 'build', 'name': 'Pipeline', 'state': 'SUCCESSFUL'},
                           {'key': 'lint', 'state': 'FAILED'}, {'key': 'e2e', 'state': 'INPROGRESS'},
                           {'key': 'old', 'state': 'STOPPED'}]}
    f, op = forge({
        ('GET', BASE + '/pullrequests/12'): PR,
        ('GET', BASE + '/pullrequests/12/diffstat'): {'values': [{'new': {'path': 'a.py'}, 'old': None},
                                                                  {'new': None, 'old': {'path': 'gone.py'}}],
                                                       'next': 'https://api.bitbucket.org/2.0' + BASE
                                                               + '/pullrequests/12/diffstat?page=2'},
        ('GET', BASE + '/pullrequests/12/statuses'): statuses})
    op.routes[('GET', BASE + '/pullrequests/12/diffstat')] = [
        op.routes[('GET', BASE + '/pullrequests/12/diffstat')], {'values': [{'new': {'path': 'b.py'}}]}]
    assert f.pr(12) == {'number': 12, 'state': 'open', 'draft': False, 'merged': False, 'head_sha': 'abc123def456',
                        'base': 'main', 'head_ref': 'alok/a-claude-auto-runner/feat/x',
                        'url': 'https://bitbucket.org/marc/callcenter/pull-requests/12', 'author': 'alok'}
    assert f.changed_files(12) == ['a.py', 'gone.py', 'b.py']                    # follows `next`
    assert f.checks(12) == [{'name': 'Pipeline', 'state': 'success'}, {'name': 'lint', 'state': 'failure'},
                            {'name': 'e2e', 'state': 'pending'}, {'name': 'old', 'state': 'failure'}]
    assert f.reviews(12) == [{'user': 'rev', 'state': 'APPROVED', 'commit_id': 'abc123def456'},
                             {'user': 'qa', 'state': 'CHANGES_REQUESTED', 'commit_id': 'abc123def456'}]


def test_merged_and_declined_states():
    f, _ = forge({('GET', BASE + '/pullrequests/12'): dict(PR, state='MERGED')})
    assert f.pr(12)['merged'] is True and f.pr(12)['state'] == 'closed'
    f, _ = forge({('GET', BASE + '/pullrequests/12'): dict(PR, state='DECLINED')})
    assert f.pr(12)['merged'] is False and f.pr(12)['state'] == 'closed'


def test_base_checks_resolve_the_branch_head():
    f, op = forge({('GET', BASE + '/refs/branches/main'): {'target': {'hash': 'fff111'}},
                   ('GET', BASE + '/commit/fff111/statuses'): {'values': [{'key': 'b', 'state': 'SUCCESSFUL'}]}})
    assert f.base_checks('main') == [{'name': 'b', 'state': 'success'}]


def test_merge_at_the_checked_head_only():
    merged = dict(PR, state='MERGED', merge_commit={'hash': 'merge999'})
    f, op = forge({('GET', BASE + '/pullrequests/12'): PR, ('POST', BASE + '/pullrequests/12/merge'): merged})
    assert f.merge(12, 'abc123def456', 'squash') == {'merged': True, 'sha': 'merge999'}
    post = [c for c in op.calls if c[0] == 'POST'][0]
    assert post[3] == {'type': 'pullrequest', 'merge_strategy': 'squash', 'close_source_branch': False}
    f, op = forge({('GET', BASE + '/pullrequests/12'): PR})
    with pytest.raises(ForgeError) as e:
        f.merge(12, '0000000', 'merge')
    assert e.value.status == 409 and not [c for c in op.calls if c[0] == 'POST']            # nothing posted
    with pytest.raises(ForgeError):
        f.merge(12, 'abc123def456', 'octopus')


def test_merge_accepted_for_later():
    f, _ = forge({('GET', BASE + '/pullrequests/12'): PR, ('POST', BASE + '/pullrequests/12/merge'): (202, None)})
    assert f.merge(12, 'abc123def456', 'merge')['merged'] is True


def test_delete_branch_and_login():
    f, op = forge({('DELETE', BASE + '/refs/branches/alok%2Fa-claude-auto-runner%2Ffeat%2Fx'): (204, None),
                   ('GET', '/user'): {'nickname': 'alok'}})
    assert f.delete_branch('alok/a-claude-auto-runner/feat/x') == {'deleted': True, 'gone': False}
    assert f.delete_branch('nope') == {'deleted': False, 'gone': True}                     # 404: already gone
    assert f.login() == 'alok'
    f, _ = forge({('DELETE', BASE + '/refs/branches/x'): 403})
    with pytest.raises(ForgeError):
        f.delete_branch('x')


def test_open_find_and_update_pull_requests():
    made = {'id': 13, 'links': {'html': {'href': 'https://bitbucket.org/marc/callcenter/pull-requests/13'}}}
    f, op = forge({('POST', BASE + '/pullrequests'): (201, made),
                   ('GET', BASE + '/pullrequests'): {'values': [dict(made, draft=True)]},
                   ('PUT', BASE + '/pullrequests/13'): made})
    assert f.open_pr('feat/x', 'main', 'feat: x', 'body', draft=True) == {
        'number': 13, 'url': 'https://bitbucket.org/marc/callcenter/pull-requests/13'}
    body = op.calls[0][3]
    assert body['source'] == {'branch': {'name': 'feat/x'}} and body['destination'] == {'branch': {'name': 'main'}}
    assert body['draft'] is True and body['description'] == 'body' and body['close_source_branch'] is False
    assert f.find_open_pr('feat/x') == {'number': 13, 'url': made['links']['html']['href'], 'draft': True}
    query = op.calls[1][1]
    assert 'source.branch.name%3D%22feat%2Fx%22' in query and 'state%3D%22OPEN%22' in query
    assert f.update_pr(13, 'feat: x', 'new body', False)['number'] == 13
    assert op.calls[2][3] == {'title': 'feat: x', 'description': 'new body', 'draft': False}


def test_the_secret_never_appears_in_an_error(caplog):
    f, _ = forge({('GET', BASE + '/pullrequests/12'): 500})
    with pytest.raises(ForgeError) as e:
        f.pr(12)
    assert 'APP_SECRET_123' not in str(e.value) and 'APP_SECRET_123' not in caplog.text
    assert 'alok:' not in str(e.value)
