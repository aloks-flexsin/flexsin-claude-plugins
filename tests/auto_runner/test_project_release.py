"""Init gives a project its `release` workflow and the `version` check (central task #33, X3 and X4). Scratch folders and
git repositories only; the workflows' own steps are run locally where they are plain Python or git."""
import importlib.util
import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests.auto_runner.test_init import ai, make_repo

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('version_check_t', ROOT / 'auto-runner' / 'templates' / 'version_check.py')
vc = importlib.util.module_from_spec(spec)
sys.modules['version_check_t'] = vc
spec.loader.exec_module(vc)


def embedded_python(workflow):
    """The Python heredoc of the release workflow's step, dedented."""
    body = workflow.split("<<'PY'\n", 1)[1].split('\n          PY\n', 1)[0]
    return textwrap.dedent(body)


def run_embedded(workflow, folder):
    return subprocess.run([sys.executable, '-c', embedded_python(workflow)], cwd=folder, capture_output=True,
                          text=True, check=True).stdout.strip()


# ---------- X3: the release workflow ----------

def test_init_writes_the_release_workflow_for_a_project_with_the_changelog_on(tmp_path):
    p = make_repo(tmp_path)
    (p / 'package.json').write_text(json.dumps({'name': 'a', 'version': '0.3.1', 'scripts': {'test': 'jest'}}), encoding='utf-8')
    ai.main(['--project', str(p), '--local', '--apply'])
    wf = (p / '.github' / 'workflows' / 'release.yml').read_text(encoding='utf-8')
    assert '      - "package.json"' in wf and '      - "CHANGELOG.md"' in wf and 'branches: [main]' in wf
    assert 'contents: write' in wf and 'gh release create "${tag}"' in wf and 'tag="v${version}"' in wf
    assert 'git push' not in wf and 'git commit' not in wf
    assert run_embedded(wf, p) == '0.3.1'
    ai.main(['--project', str(p), '--remove', '--apply'])                   # unedited: init's remove takes it away
    assert not (p / '.github' / 'workflows' / 'release.yml').exists()


def test_tag_format_and_a_changelog_only_project(tmp_path):
    wf = ai.release_workflow('main', [], 'CHANGELOG.md', 'app-v{version}')
    assert 'tag="app-v${version}"' in wf and '      - "CHANGELOG.md"' in wf
    (tmp_path / 'CHANGELOG.md').write_text('# Changelog\n\n## [Unreleased]\n\n## [1.4.0] - 2026-11-01\n\n## [1.10.2] - x\n',
                                           encoding='utf-8')
    assert run_embedded(wf, tmp_path) == '1.10.2'
    assert run_embedded(ai.release_workflow('main', [], 'NONE.md', 'v{version}'), tmp_path) == ''


def test_the_notes_are_that_versions_section(tmp_path):
    wf = ai.release_workflow('main', [], 'CHANGELOG.md', 'v{version}')
    awk = next(line.strip() for line in wf.splitlines() if line.strip().startswith('awk '))
    (tmp_path / 'CHANGELOG.md').write_text('## [Unreleased]\n\n## [0.2.0] - d\n\n### Added\n- New thing.\n\n## [0.1.0] - d\n- Old.\n',
                                           encoding='utf-8')
    done = subprocess.run(['bash', '-c', 'version=0.2.0; ' + awk.replace(' > notes.md', '')], cwd=tmp_path,
                          capture_output=True, text=True, check=True)
    out = done.stdout
    assert '- New thing.' in out and 'Old.' not in out, (out, done.stderr)


def test_existing_files_and_the_changelog_off_mean_nothing_is_written(tmp_path):
    p = make_repo(tmp_path)
    (p / '.github' / 'workflows').mkdir(parents=True)
    (p / '.github' / 'workflows' / 'release.yml').write_text('mine\n', encoding='utf-8')
    (p / '.github' / 'workflows' / 'version.yml').write_text('mine\n', encoding='utf-8')
    ai.main(['--project', str(p), '--local', '--apply'])
    assert (p / '.github' / 'workflows' / 'release.yml').read_text(encoding='utf-8') == 'mine\n'
    assert not (p / '.github' / 'scripts' / 'version_check.py').exists()
    q = make_repo(tmp_path, name='off')
    (q / '.claude').mkdir()
    (q / '.claude' / 'auto.json').write_text(json.dumps({'test_command': 'x'}), encoding='utf-8')
    assert ai.release_files(q, 'main', None) == []


# ---------- X4: the version check ----------

def test_init_writes_the_version_workflow_and_its_script(tmp_path):
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local', '--apply'])
    wf = (p / '.github' / 'workflows' / 'version.yml').read_text(encoding='utf-8')
    assert 'pull_request:' in wf and 'python .github/scripts/version_check.py --base' in wf and 'no-changelog' in wf
    script = (p / '.github' / 'scripts' / 'version_check.py').read_text(encoding='utf-8')
    assert script == (ROOT / 'auto-runner' / 'templates' / 'version_check.py').read_text(encoding='utf-8')


def reader(files):
    return lambda path: files.get(path)


PKG = lambda v: json.dumps({'name': 'a', 'version': v})        # noqa: E731
LOG = lambda v: f'# Changelog\n\n## [Unreleased]\n\n## [{v}] - 2026-11-01\n' if v else '# Changelog\n\n## [Unreleased]\n'  # noqa: E731


def test_agreeing_files_and_a_changelog_line_pass():
    now = reader({'package.json': PKG('0.2.0'), 'CHANGELOG.md': LOG('0.2.0')})
    base = reader({'package.json': PKG('0.1.0'), 'CHANGELOG.md': LOG('0.1.0')})
    assert vc.problems(now, base, ['src/app.js', 'CHANGELOG.md'], ['+- A thing.']) == []


def test_before_the_first_release_only_the_files_must_agree():
    now = reader({'package.json': PKG('0.1.0'), 'CHANGELOG.md': LOG(None)})
    assert vc.problems(now, now, ['src/app.js'], ['+- A thing.']) == []
    both = reader({'package.json': PKG('0.1.0'), 'pyproject.toml': '[project]\nversion = "0.2.0"\n', 'CHANGELOG.md': LOG(None)})
    [problem] = vc.problems(both, both, [], [])
    assert 'package.json says 0.1.0' in problem and 'pyproject.toml says 0.2.0' in problem


def test_disagreement_a_missing_line_and_a_step_back_fail():
    now = reader({'package.json': PKG('0.2.0'), 'CHANGELOG.md': LOG('0.1.0')})
    assert 'CHANGELOG.md says 0.1.0' in vc.problems(now, now, [], [])[0]
    same = reader({'package.json': PKG('0.1.0'), 'CHANGELOG.md': LOG('0.1.0')})
    [missing] = vc.problems(same, same, ['src/app.js'], [])
    assert 'gained no entry' in missing and 'src/app.js' in missing
    assert vc.problems(same, same, ['src/app.js'], [], no_changelog=True) == []
    assert vc.problems(same, same, ['docs/guide.md', 'README.md', '.auto/queue.md'], []) == []
    back = reader({'package.json': PKG('0.3.0'), 'CHANGELOG.md': LOG('0.3.0')})
    assert vc.problems(same, back, [], [])[-1] == 'the version goes back from 0.3.0 to 0.1.0'


def test_release_version_files_from_the_config_count():
    now = reader({'.claude/auto.json': json.dumps({'release': {'version_files': ['app/VERSION.txt']}}),
                  'app/VERSION.txt': '0.4.0\n', 'CHANGELOG.md': LOG('0.5.0')})
    assert 'app/VERSION.txt says 0.4.0' in vc.problems(now, now, [], [])[0]


def test_the_script_runs_on_a_git_repository(tmp_path):
    def git(*args):
        subprocess.run(['git', '-C', str(tmp_path), *args], check=True, capture_output=True)
    git('init', '-q', '-b', 'main')
    (tmp_path / 'package.json').write_text(PKG('0.1.0'), encoding='utf-8')
    (tmp_path / 'CHANGELOG.md').write_text(LOG('0.1.0'), encoding='utf-8')
    git('add', '-A')
    git('-c', 'user.email=t@e.com', '-c', 'user.name=T', 'commit', '-q', '-m', 'base')
    git('switch', '-q', '-c', 'work')
    (tmp_path / 'app.js').write_text('x', encoding='utf-8')
    git('add', '-A')
    git('-c', 'user.email=t@e.com', '-c', 'user.name=T', 'commit', '-q', '-m', 'work')
    script = ROOT / 'auto-runner' / 'templates' / 'version_check.py'
    run = lambda *a: subprocess.run([sys.executable, str(script), '--base', 'main', *a], cwd=tmp_path,  # noqa: E731
                                    capture_output=True, text=True)
    out = run()
    assert out.returncode == 1 and 'gained no entry' in out.stdout
    assert run('--no-changelog').returncode == 0
