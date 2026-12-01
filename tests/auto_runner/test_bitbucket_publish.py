"""auto-runner plugin: on a Bitbucket repository the runner opens or reuses its pull request through the Bitbucket API,
never `gh` (central task T-40, K2). The remote's fetch URL is a bitbucket.org address and its push URL a local bare
repository; the Bitbucket client is a fake: nothing reaches the network."""
import sys

import pytest

from tests.auto_runner.test_publish import bare_origin, configure, events_of, remote_branches
from tests.auto_runner.test_runner import ar, picking_agent, project, sh  # noqa: F401  (project is a fixture)

URL = 'git@bitbucket.org:marc/callcenter.git'


class FakeBitbucket:
    """Stands in for autoforge.BitbucketForge: records what the runner asks for."""
    made = []

    def __init__(self, path, *a, **k):
        self.path, self.calls, self.open = path, [], dict(FakeBitbucket.existing or {}) or None
        FakeBitbucket.made.append(self)

    def find_open_pr(self, head):
        self.calls.append(('find', head))
        return self.open

    def open_pr(self, head, base, title, description, draft=False):
        self.calls.append(('open', head, base, title, description, draft))
        return {'number': 5, 'url': 'https://bitbucket.org/marc/callcenter/pull-requests/5'}

    def update_pr(self, number, title, description, draft):
        self.calls.append(('update', number, title, description, draft))
        return {'number': number, 'url': f'https://bitbucket.org/marc/callcenter/pull-requests/{number}'}


@pytest.fixture
def bitbucket(project, tmp_path, monkeypatch):
    bare = bare_origin(project, tmp_path)
    sh(project, 'remote', 'set-url', 'origin', URL)                      # the remote as configured: Bitbucket
    sh(project, 'config', f'url.{bare}.insteadOf', URL)                 # where git really fetches and pushes
    configure_local(project)
    forge_mod = ar.autoforge
    FakeBitbucket.made, FakeBitbucket.existing = [], None
    monkeypatch.setattr(forge_mod, 'BitbucketForge', FakeBitbucket)
    return bare


def configure_local(p):
    import json
    data = json.loads((p / '.claude' / 'auto.json').read_text(encoding='utf-8'))
    data['publish'] = {'push': True, 'pull_request': True}
    (p / '.claude' / 'auto.json').write_text(json.dumps(data), encoding='utf-8')
    sh(p, 'add', '.claude/auto.json')
    sh(p, 'commit', '-q', '-m', 'cfg')
    sh(p, 'push', '-q', 'origin', 'main')


def no_gh(argv, cwd):
    raise AssertionError('gh must not be called for a Bitbucket repository')


def test_a_finished_run_opens_one_bitbucket_pull_request(project, bitbucket):
    assert ar.run(project, max_iterations=3, claude=picking_agent(), pr_runner=no_gh) == 0
    [client] = FakeBitbucket.made
    assert client.path == 'marc/callcenter'
    [branch] = remote_branches(bitbucket)
    find, opened = client.calls
    assert find == ('find', branch)
    assert opened[:3] == ('open', branch, 'main') and opened[5] is False
    assert opened[4].startswith('# Pull Request: ') and '**Status:** Ready for Review' in opened[4]
    detail = events_of(project, 'publish')[0]['detail']
    assert detail['pr_url'] == 'https://bitbucket.org/marc/callcenter/pull-requests/5' and detail['pushed'] is True


def test_a_stopped_run_opens_a_draft(project, bitbucket):
    assert ar.run(project, max_iterations=1, claude=picking_agent(), pr_runner=no_gh) == 0        # A2 still open
    opened = [c for c in FakeBitbucket.made[0].calls if c[0] == 'open'][0]
    assert opened[5] is True and '**Status:** Draft' in opened[4]


def test_an_open_pull_request_is_reused_updated_and_marked_ready(project, bitbucket):
    FakeBitbucket.existing = {'number': 9, 'url': 'https://bitbucket.org/marc/callcenter/pull-requests/9', 'draft': True}
    assert ar.run(project, max_iterations=3, claude=picking_agent(), pr_runner=no_gh) == 0
    calls = FakeBitbucket.made[0].calls
    assert not [c for c in calls if c[0] == 'open']
    update = [c for c in calls if c[0] == 'update'][0]
    assert update[1] == 9 and update[4] is False and update[3].startswith('# Pull Request: ')
    detail = events_of(project, 'publish')[0]['detail']
    assert detail['pr_url'].endswith('/pull-requests/9') and detail['pr_existing'] is True


def test_no_credentials_is_a_pr_error_and_the_push_still_counts(project, bitbucket, monkeypatch):
    forge_mod = ar.autoforge

    class NoCreds(FakeBitbucket):
        def find_open_pr(self, head):
            raise forge_mod.ForgeError('no Bitbucket credentials: set AUTO_RUNNER_BITBUCKET_USER and ...')
    monkeypatch.setattr(forge_mod, 'BitbucketForge', NoCreds)
    assert ar.run(project, max_iterations=3, claude=picking_agent(), pr_runner=no_gh) == 0
    detail = events_of(project, 'publish')[0]['detail']
    assert detail['pushed'] is True and 'AUTO_RUNNER_BITBUCKET_USER' in detail['pr_error'] and 'pr_url' not in detail
    assert len(remote_branches(bitbucket)) == 1
