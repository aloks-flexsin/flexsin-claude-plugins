"""The Supervisor on a Bitbucket repository (central task T-40, K3): pull request links of both shapes, the forge picked
from the clone's origin, and a pass that merges a done task's green, approved Bitbucket pull request once."""
import subprocess

from central import tasks, ui

from tests.auto_runner.fake_forge import FakeForge

from .test_repo_url import AT, conn, world  # noqa: F401  (fixtures)
from .test_supervisor_e2e import (GOOD, MERGER, add, audit_for, decide, http_for, post_plan, pr_entry, reader, sup,
                                  sup_mod, take)  # noqa: F401  (sup is a fixture)
from .test_tasks import START, api, clock, team  # noqa: F401  (fixtures)

BB = 'https://bitbucket.org/marc/callcenter/pull-requests/%d'


def test_pull_request_links_of_both_shapes():
    assert sup_mod.pr_number(BB % 12) == 12 and sup_mod.pr_number('https://github.com/o/r/pull/7') == 7
    assert sup_mod.pr_number('https://bitbucket.org/marc/callcenter/branches') is None
    assert ui.pr_label(BB % 12) == '#12' and ui.pr_label('https://github.com/o/r/pull/7') == '#7'
    assert ui.pr_label('https://example.com/x') == 'https://example.com/x'


def test_the_forge_follows_the_origin(tmp_path):
    def clone(url):
        d = tmp_path / str(abs(hash(url)))
        d.mkdir()
        subprocess.run(['git', 'init', '-q', str(d)], check=True)
        subprocess.run(['git', '-C', str(d), 'remote', 'add', 'origin', url], check=True)
        return d
    assert sup_mod.origin_repo(clone('git@bitbucket.org:marc/callcenter.git')) == 'bitbucket:marc/callcenter'
    assert sup_mod.origin_repo(clone('https://github.com/acme/web.git')) == 'acme/web'
    assert sup_mod.origin_repo(clone('https://gitlab.com/acme/web.git')) is None
    assert type(sup_mod.forge_for_repo('bitbucket:marc/callcenter')).__name__ == 'BitbucketForge'
    assert sup_mod.forge_for_repo('bitbucket:marc/callcenter').repo == 'marc/callcenter'
    assert type(sup_mod.forge_for_repo('acme/web', 'gh')).__name__ == 'GithubForge'
    settings, missing = sup_mod.resolve_settings({}, repo_dir=str(clone('git@bitbucket.org:marc/x.git')),
                                                 run=lambda *a, **k: subprocess.CompletedProcess(a, 1, '', ''))
    assert settings['repo'] == 'bitbucket:marc/x'


def test_a_pass_merges_a_green_approved_bitbucket_pull_request_once(app, team, conn, sup):
    http = http_for(app, sup)
    n = add(team)
    post_plan(app, team, n, GOOD)
    assert decide(team, n, 'approve').status_code == 302
    got = take(app, team)
    resp = api(app, 'POST', '/api/v1/tasks/%d/report' % n, team['token']['dev'],
               dict(claim=got['claim'], result='done', branch='b/%d' % n, pr_url=BB % 21))
    assert resp.get_json()['task']['status'] == 'done'
    forge = FakeForge({21: pr_entry(sha='abc123def456')})
    out = sup_mod.run_pass('alpha', http, reader(), 'origin/main', forge, MERGER)
    assert [(m['task'], m['outcome']) for m in out['merges']] == [(n, 'merged')]
    assert forge.merges == [(21, 'abc123def456', 'squash')]
    assert tasks.get(conn, team['alpha']['id'], n)['merged_at']
    again = sup_mod.run_pass('alpha', http, reader(), 'origin/main', forge, MERGER)
    assert again['merges'] == [] and len(forge.merges) == 1 and len(audit_for(conn, 'supervisor.merge.done')) == 1
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % n).get_data(as_text=True)
    assert '#21' in page
