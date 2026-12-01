"""auto-runner plugin: /auto-runner:setup on a Bitbucket repository (central task T-40, K4): a bitbucket-pipelines.yml
test check instead of the GitHub workflows, and a note when the Bitbucket credentials are missing."""
import json

from tests.auto_runner.test_init import ai, make_repo
from tests.auto_runner.test_runner import sh

LOCAL = {'local': True}                        # --local: no central service (what main passes)
CREDS = {'AUTO_RUNNER_BITBUCKET_USER': 'alok', 'AUTO_RUNNER_BITBUCKET_PASSWORD': 'x'}


def bitbucket_repo(tmp_path, name='proj'):
    p = make_repo(tmp_path, name=name)
    sh(p, 'remote', 'add', 'origin', 'git@bitbucket.org:marc/callcenter.git')
    (p / 'tests').mkdir(exist_ok=True)
    (p / 'tests' / 'test_x.py').write_text('def test_x():\n    pass\n', encoding='utf-8')
    return p


def test_a_bitbucket_checkout_gets_pipelines_and_no_github_files(tmp_path, monkeypatch):
    for k, v in CREDS.items():
        monkeypatch.setenv(k, v)
    p = bitbucket_repo(tmp_path)
    plan = ai.make_plan(p, LOCAL)
    assert plan['test_cmd'] == 'python -m pytest -q' and plan['ci_path'] == p / 'bitbucket-pipelines.yml'
    text = plan['ci_text']
    assert 'image: python:3.12' in text and 'pull-requests:' in text and "'**':" in text
    assert '          - python -m pytest -q\n' in text and 'pip install --upgrade pip pytest' in text
    assert plan['release_files'] == [] and any('GitHub Actions only' in n for n in plan['notes'])
    assert not any('credentials are missing' in n for n in plan['notes'])
    assert any(line.startswith('bitbucket-pipelines.yml: create') for line in ai.describe(plan))
    ai.main(['--project', str(p), '--local', '--apply'])
    assert (p / 'bitbucket-pipelines.yml').exists() and not (p / '.github').exists()


def test_an_existing_pipelines_file_is_left_alone(tmp_path):
    p = bitbucket_repo(tmp_path)
    (p / 'bitbucket-pipelines.yml').write_text('mine\n', encoding='utf-8')
    plan = ai.make_plan(p, LOCAL)
    assert plan['ci_path'] is None
    ai.main(['--project', str(p), '--local', '--apply'])
    assert (p / 'bitbucket-pipelines.yml').read_text(encoding='utf-8') == 'mine\n'


def test_missing_credentials_are_named(tmp_path, monkeypatch):
    for k in ('AUTO_RUNNER_BITBUCKET_USER', 'AUTO_RUNNER_BITBUCKET_PASSWORD', 'AUTO_RUNNER_BITBUCKET_TOKEN'):
        monkeypatch.delenv(k, raising=False)
    plan = ai.make_plan(bitbucket_repo(tmp_path), LOCAL)
    [note] = [n for n in plan['notes'] if 'credentials are missing' in n]
    assert 'AUTO_RUNNER_BITBUCKET_USER' in note and 'AUTO_RUNNER_BITBUCKET_TOKEN' in note


def test_a_github_checkout_is_unchanged(tmp_path):
    p = make_repo(tmp_path, name='gh')
    sh(p, 'remote', 'add', 'origin', 'https://github.com/acme/web.git')
    (p / 'tests').mkdir(exist_ok=True)
    (p / 'tests' / 'test_x.py').write_text('def test_x():\n    pass\n', encoding='utf-8')
    plan = ai.make_plan(p, LOCAL)
    assert plan['ci_path'] == p / '.github' / 'workflows' / 'tests.yml'
    assert not any('Bitbucket' in n for n in plan['notes'])
