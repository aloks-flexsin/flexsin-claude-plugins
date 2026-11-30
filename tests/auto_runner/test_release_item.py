"""auto-runner plugin: an item marked `*Release:* next` is released by the runner itself, without an agent (central
task #33, X1). A scratch git repo, a fake claude that fails when called, and the task fake for the central report."""
import json

import pytest

from tests.auto_runner.fake_central import FakeTasks
from tests.auto_runner.test_resume_request import ENV, aw, sender
from tests.auto_runner.test_runner import ar, picking_agent, project, sh, write_queue  # noqa: F401  (project is a fixture)

REL = ('- [ ] **R1 Release 0.2.0.** Make release 0.2.0 from the Unreleased changelog entries.\n'
       '  *Acceptance:* one commit "Release 0.2.0" holding the changelog and the version files it bumps.\n'
       '  *Release:* next\n  *Slice:* 1 Release\n  *Kind:* internal\n')
WORK = ('- [ ] **W1 Small change.** Make a small file, with enough words to pass any length rule we have here.\n'
        '  *Acceptance:* the file exists.\n')
FEATURE = ('# Changelog\n\n## [Unreleased]\n\n### Added\n- You can now export the table as CSV. _(A1 Export; commit abc1234; '
           'acceptance: x; tests: pass)_\n')
INTERNAL = FEATURE.replace('### Added', '### Internal')


def no_agent(cmd, cwd):
    raise AssertionError('a release item must not start an agent')


def setup(p, changelog=FEATURE, items=REL):
    (p / 'package.json').write_text('{\n  "name": "app",\n  "version": "0.1.0"\n}\n', encoding='utf-8')
    (p / 'CHANGELOG.md').write_text(changelog, encoding='utf-8')
    sh(p, 'add', 'package.json', 'CHANGELOG.md')
    sh(p, 'commit', '-q', '-m', 'app')
    write_queue(p, '# Queue\n\n' + items + '\n## Needs a person\n- nothing\n')


def wt_of(p):
    return p.parent / (p.name + '-auto')


def branch_log(p):
    return ar.git(wt_of(p), 'log', '--format=%s%n%b---', 'main..HEAD')


def test_a_release_item_makes_one_release_commit_without_an_agent(project):
    setup(project)
    assert ar.run(project, max_iterations=2, claude=no_agent) == 0
    wt = wt_of(project)
    [sha] = ar.git(wt, 'rev-list', 'main..HEAD').split()
    files = sorted(ar.git(wt, 'show', '--name-only', '--format=', sha).split())
    assert files == ['CHANGELOG.md', 'package.json']
    log = branch_log(project)
    assert log.startswith('Release 0.2.0') and 'Auto-Runner-Done: R1' in log
    assert json.loads((wt / 'package.json').read_text(encoding='utf-8'))['version'] == '0.2.0'
    text = (wt / 'CHANGELOG.md').read_text(encoding='utf-8')
    assert '## [Unreleased]\n\n## [0.2.0] - ' in text and ar.autochange.unreleased_entries(text) == {}
    assert not (wt / '.auto' / 'changes' / 'R1.txt').exists()
    pq = (project / '.auto' / 'queue.md').read_text(encoding='utf-8')
    assert '- [x] **R1 ' in pq


def test_nothing_releasable_means_no_commit_no_push_and_the_item_done(project, tmp_path, capsys):
    setup(project, INTERNAL)
    bare = tmp_path / 'origin.git'
    sh(tmp_path, 'init', '-q', '--bare', '-b', 'main', str(bare))
    sh(project, 'remote', 'add', 'origin', str(bare))
    sh(project, 'push', '-q', 'origin', 'main')
    calls = []
    assert ar.run(project, max_iterations=2, claude=no_agent, pr_runner=lambda argv, cwd: calls.append(argv) or (0, '')) == 0
    assert ar.git(wt_of(project), 'rev-list', '--count', 'main..HEAD') == '0' and calls == []
    statuses = dict((i, (s, d)) for i, s, d in ar.queue.statuses((project / '.auto' / 'queue.md').read_text(encoding='utf-8')))
    assert statuses['R1'] == ('done', 'no release needed')
    assert 'no release needed' in capsys.readouterr().out


def test_a_release_item_after_work_still_publishes_that_work(project, tmp_path):
    setup(project, INTERNAL, WORK + REL)
    bare = tmp_path / 'origin.git'
    sh(tmp_path, 'init', '-q', '--bare', '-b', 'main', str(bare))
    sh(project, 'remote', 'add', 'origin', str(bare))
    sh(project, 'push', '-q', 'origin', 'main')
    gh = []
    calls = []

    def agent(cmd, cwd):
        return picking_agent(calls)(cmd, cwd)
    assert ar.run(project, max_iterations=3, claude=agent,
                  pr_runner=lambda argv, cwd: gh.append(argv) or (0, 'https://github.com/o/r/pull/3\n')) == 0
    assert calls == ['W1'] and gh and gh[0][:3] == ['gh', 'pr', 'create']


def test_validation_accepts_only_next():
    queue_text = '# Queue\n\n## Needs a person\n'
    assert ar.queue.validate(queue_text, REL)[1] == []
    errors = ar.queue.validate(queue_text, REL.replace('*Release:* next', '*Release:* later'))[1]
    assert errors and 'must be "next"' in errors[0]
    assert ar.queue.parse_release(WORK) is False


def test_central_hears_no_release_needed(project, monkeypatch):
    setup(project, INTERNAL)
    cfg_path = project / '.claude' / 'auto.json'
    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    cfg['central'] = {'enabled': True, 'url': 'https://central.example', 'project': 'acme-web'}
    cfg_path.write_text(json.dumps(cfg), encoding='utf-8')
    ar.git(project, 'commit', '-q', '-am', 'central')
    write_queue(project, '# Queue\n\n## Needs a person\n- nothing\n')
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    svc = FakeTasks()
    svc.add(9, 'Release 0.2.0').update(status='approved', plan='# Release 0.2.0\n\n## Intent\nRelease.\n', items=REL)
    out = aw.step(project, no_agent, ENV, sender(svc))
    assert out['ok'] is True
    assert svc.reports[-1]['result'] == 'done' and svc.reports[-1]['note'] == 'no release needed'
