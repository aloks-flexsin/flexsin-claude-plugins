"""auto-runner plugin: init (preview/apply/remove) and the runner's safety preflight, on scratch git repos."""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent.parent / 'auto-runner' / 'bin'


def _mod(name, file):
    spec = importlib.util.spec_from_file_location(name, BIN / file)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


ai = _mod('autorunner_init_t', 'auto_init.py')
ar = _mod('autorunner_run_t2', 'auto_run.py')
safe = ar.autosafe

PY = f'"{sys.executable}"'
GREEN = f'{PY} -c "import sys; sys.exit(0)"'


def sh(cwd, *args):
    subprocess.run(['git', '-C', str(cwd), *args], check=True, capture_output=True)


def make_repo(tmp_path, branch='main', commit=True, name='proj'):
    p = tmp_path / name
    p.mkdir()
    sh(p, 'init', '-q', '-b', branch)
    sh(p, 'config', 'user.email', 't@example.com')
    sh(p, 'config', 'user.name', 'T')
    (p / 'README.md').write_text('x', encoding='utf-8')
    if commit:
        sh(p, 'add', 'README.md')
        sh(p, 'commit', '-q', '-m', 'init')
    return p


def settings_of(p):
    return json.loads((p / '.claude' / 'settings.json').read_text(encoding='utf-8'))


def ready(p, **cfg):
    """A project that passes the preflight."""
    (p / '.claude').mkdir(exist_ok=True)
    (p / '.claude' / 'settings.json').write_text(json.dumps({'permissions': {'deny': safe.required_rules('main')}}), encoding='utf-8')
    c = {'test_command': GREEN}
    c.update(cfg)
    (p / '.claude' / 'auto.json').write_text(json.dumps(c), encoding='utf-8')
    (p / '.auto').mkdir(exist_ok=True)
    (p / '.auto' / 'queue.md').write_text('# Queue\n', encoding='utf-8')
    sh(p, 'add', '.claude')
    sh(p, 'commit', '-q', '-m', 'setup')


# ---------- init ----------

def test_preview_writes_nothing(tmp_path, capsys):
    p = make_repo(tmp_path)
    assert ai.main(['--project', str(p), '--local']) == 0
    assert 'Preview only' in capsys.readouterr().out
    assert not (p / '.claude').exists() and not (p / '.auto').exists() and not (p / '.gitignore').exists()


def test_existing_settings_survive_and_duplicates_are_skipped(tmp_path):
    p = make_repo(tmp_path)
    (p / '.claude').mkdir()
    original = {'model': 'x', 'permissions': {'allow': ['Bash(ls:*)'], 'deny': ['Bash(git push:*)', 'Bash(rm:*)']}, 'env': {'A': '1'}}
    (p / '.claude' / 'settings.json').write_text(json.dumps(original), encoding='utf-8')
    assert ai.main(['--project', str(p), '--local', '--apply']) == 0
    s = settings_of(p)
    assert s['model'] == 'x' and s['env'] == {'A': '1'} and s['permissions']['allow'] == ['Bash(ls:*)']
    assert s['permissions']['deny'][:2] == ['Bash(git push:*)', 'Bash(rm:*)']
    assert s['permissions']['deny'].count('Bash(git push:*)') == 1
    assert not safe.missing_rules(s, 'main')


def test_second_apply_changes_nothing(tmp_path, capsys):
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local', '--apply'])
    snap = {f.relative_to(p).as_posix(): f.read_bytes() for f in p.rglob('*') if f.is_file() and '.git' not in f.relative_to(p).parts}
    capsys.readouterr()
    assert ai.main(['--project', str(p), '--local', '--apply']) == 0
    assert 'Nothing to do' in capsys.readouterr().out
    after = {f.relative_to(p).as_posix(): f.read_bytes() for f in p.rglob('*') if f.is_file() and '.git' not in f.relative_to(p).parts}
    assert snap == after


PLUGIN_KEYS = {'enabledPlugins': {'auto-runner@flexsin-claude-plugins': True},
               'extraKnownMarketplaces': {'flexsin-claude-plugins':
                                          {'source': {'source': 'github', 'repo': 'aloks-flexsin/flexsin-claude-plugins'}}}}


def test_init_makes_the_project_load_the_plugin_and_remove_takes_it_back(tmp_path, capsys):
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local'])
    out = capsys.readouterr().out
    assert 'auto-runner@flexsin-claude-plugins' in out and 'aloks-flexsin/flexsin-claude-plugins' in out
    ai.main(['--project', str(p), '--local', '--apply'])
    s = settings_of(p)
    assert s['enabledPlugins'] == PLUGIN_KEYS['enabledPlugins']
    assert s['extraKnownMarketplaces'] == PLUGIN_KEYS['extraKnownMarketplaces']
    ai.main(['--project', str(p), '--remove', '--apply'])
    assert not (p / '.claude' / 'settings.json').exists()


def test_other_plugins_and_marketplaces_are_kept(tmp_path):
    p = make_repo(tmp_path)
    (p / '.claude').mkdir()
    mine = {'extraKnownMarketplaces': {'acme': {'source': {'source': 'github', 'repo': 'acme/plugins'}}},
            'enabledPlugins': {'linter@acme': True}}
    (p / '.claude' / 'settings.json').write_text(json.dumps(mine), encoding='utf-8')
    ai.main(['--project', str(p), '--local', '--apply'])
    s = settings_of(p)
    assert s['extraKnownMarketplaces'] == {**mine['extraKnownMarketplaces'], **PLUGIN_KEYS['extraKnownMarketplaces']}
    assert s['enabledPlugins'] == {'linter@acme': True, 'auto-runner@flexsin-claude-plugins': True}
    ai.main(['--project', str(p), '--remove', '--apply'])
    assert settings_of(p)['extraKnownMarketplaces'] == mine['extraKnownMarketplaces']
    assert settings_of(p)['enabledPlugins'] == {'linter@acme': True}


def test_a_plugin_turned_off_on_purpose_is_left_alone(tmp_path, capsys):
    p = make_repo(tmp_path)
    (p / '.claude').mkdir()
    off = {'enabledPlugins': {'auto-runner@flexsin-claude-plugins': False},
           'extraKnownMarketplaces': {'flexsin-claude-plugins': {'source': {'source': 'github', 'repo': 'other/fork'}}}}
    (p / '.claude' / 'settings.json').write_text(json.dumps(off), encoding='utf-8')
    ai.main(['--project', str(p), '--local', '--apply'])
    assert 'enabledPlugins' not in capsys.readouterr().out
    assert settings_of(p)['enabledPlugins'] == off['enabledPlugins']
    assert settings_of(p)['extraKnownMarketplaces'] == off['extraKnownMarketplaces']


def test_only_the_missing_plugin_key_is_written(tmp_path):
    p = make_repo(tmp_path)
    (p / '.claude').mkdir()
    (p / '.claude' / 'settings.json').write_text(json.dumps(PLUGIN_KEYS['extraKnownMarketplaces'] and
                                                            {'extraKnownMarketplaces': PLUGIN_KEYS['extraKnownMarketplaces']}),
                                                 encoding='utf-8')
    plan = ai.make_plan(p, {'local': True})
    assert list(plan['plugin_keys']) == ['enabledPlugins']
    ai.apply(plan)
    ai.remove(p)
    assert settings_of(p)['extraKnownMarketplaces'] == PLUGIN_KEYS['extraKnownMarketplaces']   # init did not write it
    assert 'enabledPlugins' not in settings_of(p)


def test_an_entry_changed_after_init_survives_remove(tmp_path):
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local', '--apply'])
    s = settings_of(p)
    s['enabledPlugins']['auto-runner@flexsin-claude-plugins'] = False
    (p / '.claude' / 'settings.json').write_text(json.dumps(s), encoding='utf-8')
    ai.main(['--project', str(p), '--remove', '--apply'])
    assert settings_of(p)['enabledPlugins'] == {'auto-runner@flexsin-claude-plugins': False}


def test_init_sets_the_auto_compact_limit_and_remove_takes_it_away(tmp_path, capsys):
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local'])
    assert 'add "autoCompactWindow": 400000' in capsys.readouterr().out
    ai.main(['--project', str(p), '--local', '--apply'])
    assert settings_of(p)['autoCompactWindow'] == 400000
    ai.main(['--project', str(p), '--remove', '--apply'])
    assert not (p / '.claude' / 'settings.json').exists()


def test_a_project_set_up_earlier_gets_the_limit_on_the_next_init(tmp_path):
    p = make_repo(tmp_path)
    ready(p)
    before = settings_of(p)
    plan = ai.make_plan(p, {'local': True})
    plan['rules'] = []                                        # the rules are there; the limit and the plugin are not
    ai.apply(plan)
    assert settings_of(p) == dict(before, autoCompactWindow=400000, **PLUGIN_KEYS)
    assert '.claude/settings.json' in plan['written']
    ai.remove(p)
    assert settings_of(p) == before


@pytest.mark.parametrize('mine', [200000, None])
def test_a_limit_already_there_is_kept(tmp_path, capsys, mine):
    p = make_repo(tmp_path)
    (p / '.claude').mkdir()
    (p / '.claude' / 'settings.json').write_text(json.dumps({'autoCompactWindow': mine}), encoding='utf-8')
    ai.main(['--project', str(p), '--local', '--apply'])
    assert settings_of(p)['autoCompactWindow'] == mine and 'autoCompactWindow' not in capsys.readouterr().out
    ai.main(['--project', str(p), '--remove', '--apply'])
    assert settings_of(p)['autoCompactWindow'] == mine


def test_a_limit_changed_after_init_survives_remove(tmp_path):
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local', '--apply'])
    s = settings_of(p)
    (p / '.claude' / 'settings.json').write_text(json.dumps(dict(s, autoCompactWindow=250000)), encoding='utf-8')
    ai.main(['--project', str(p), '--remove', '--apply'])
    assert settings_of(p)['autoCompactWindow'] == 250000


def test_apply_creates_config_queue_gitignore_and_detects_tests(tmp_path):
    p = make_repo(tmp_path)
    (p / 'package.json').write_text(json.dumps({'scripts': {'test': 'jest'}}), encoding='utf-8')
    (p / '.gitignore').write_text('node_modules', encoding='utf-8')
    ai.main(['--project', str(p), '--local', '--apply'])
    assert json.loads((p / '.claude' / 'auto.json').read_text(encoding='utf-8'))['test_command'] == 'npm test'
    assert (p / '.auto' / 'queue.md').exists()
    assert (p / '.gitignore').read_text(encoding='utf-8').splitlines() == ['node_modules', '.auto/*', '!.auto/queue.md']


@pytest.mark.parametrize('files,expected', [
    ({'tests/test_a.py': ''}, 'python -m pytest -q'),
    ({'tests/unit/test_a.py': ''}, 'python -m pytest -q'),
    ({'tests/a_test.py': ''}, 'python -m pytest -q'),
    ({'test_a.py': ''}, 'python -m pytest -q'),
    ({'tests/run_all.py': '', 'tests/test_a.py': ''}, 'python tests/run_all.py'),
    ({'run_tests.py': ''}, 'python run_tests.py'),
    ({'.venv/Scripts/python.exe': '', 'tests/test_a.py': ''}, '.venv/Scripts/python.exe -m pytest -q'),
    ({'venv/bin/python': '', 'tests/test_a.py': ''}, 'venv/bin/python -m pytest -q'),
    ({'.venv/bin/python': '', 'tests/run_all.py': ''}, '.venv/bin/python tests/run_all.py'),
    ({'package.json': '{"scripts": {"test": "jest"}}', 'tests/test_a.py': ''}, 'npm test'),
    ({'app.sln': ''}, 'dotnet test'),
    ({'go.mod': 'module x'}, 'go test ./...'),
    ({'Cargo.toml': '[package]'}, 'cargo test'),
    ({}, ''),
])
def test_test_command_detection(tmp_path, files, expected):
    p = make_repo(tmp_path)
    for rel, text in files.items():
        (p / rel).parent.mkdir(parents=True, exist_ok=True)
        (p / rel).write_text(text, encoding='utf-8')
    assert ai.detect_test_command(p)[0] == expected


def test_no_tests_found_proposes_check_only(tmp_path):
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local', '--apply'])
    assert json.loads((p / '.claude' / 'auto.json').read_text(encoding='utf-8')) == {'check_only': True, 'changelog': {'enabled': True}}


def test_existing_auto_command_scripts_and_config_are_reported_not_touched(tmp_path, capsys):
    p = make_repo(tmp_path)
    (p / '.claude' / 'commands').mkdir(parents=True)
    (p / '.claude' / 'commands' / 'auto.md').write_text('mine', encoding='utf-8')
    (p / 'scripts').mkdir()
    (p / 'scripts' / 'auto_run.ps1').write_text('mine', encoding='utf-8')
    (p / '.claude' / 'auto.json').write_text('{"test_command": "make test"}', encoding='utf-8')
    ai.main(['--project', str(p), '--local', '--apply'])
    out = capsys.readouterr().out
    assert 'commands/auto.md' in out and 'auto_run.ps1' in out
    assert (p / '.claude' / 'commands' / 'auto.md').read_text(encoding='utf-8') == 'mine'
    assert (p / '.claude' / 'auto.json').read_text(encoding='utf-8') == '{"test_command": "make test"}'


def test_rules_file_offered_only_without_claude_md(tmp_path, capsys):
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local'])
    assert 'AUTO_RULES.md' in capsys.readouterr().out and not (p / 'AUTO_RULES.md').exists()
    ai.main(['--project', str(p), '--local', '--apply', '--with-rules'])
    assert (p / 'AUTO_RULES.md').exists()
    assert json.loads((p / '.claude' / 'auto.json').read_text(encoding='utf-8'))['rules_files'] == ['AUTO_RULES.md']
    q = make_repo(tmp_path, name='other')
    (q / 'CLAUDE.md').write_text('rules', encoding='utf-8')
    ai.main(['--project', str(q), '--local', '--apply', '--with-rules'])
    assert not (q / 'AUTO_RULES.md').exists()
    assert json.loads((q / '.claude' / 'auto.json').read_text(encoding='utf-8'))['rules_files'] == ['CLAUDE.md']


def test_broken_settings_file_is_not_overwritten(tmp_path, capsys):
    p = make_repo(tmp_path)
    (p / '.claude').mkdir()
    (p / '.claude' / 'settings.json').write_text('{not json', encoding='utf-8')
    assert ai.main(['--project', str(p), '--local', '--apply']) == 1
    assert (p / '.claude' / 'settings.json').read_text(encoding='utf-8') == '{not json'


def test_master_branch_gets_a_matching_deny_rule(tmp_path):
    p = make_repo(tmp_path, branch='master')
    ai.main(['--project', str(p), '--local', '--apply'])
    deny = settings_of(p)['permissions']['deny']
    assert 'Bash(git checkout master:*)' in deny and 'Bash(git switch master:*)' in deny
    assert 'Bash(git checkout main:*)' not in deny


def test_unknown_base_branch_is_reported_and_checkout_rules_skipped(tmp_path, capsys):
    p = make_repo(tmp_path, branch='feature-x')
    ai.main(['--project', str(p), '--local', '--apply'])
    assert 'base_branch' in capsys.readouterr().out
    assert not any('checkout' in r for r in settings_of(p)['permissions']['deny'])


def test_remove_removes_only_what_init_added(tmp_path):
    p = make_repo(tmp_path)
    (p / '.claude').mkdir()
    (p / '.claude' / 'settings.json').write_text(json.dumps({'permissions': {'deny': ['Bash(git push:*)', 'Bash(rm:*)']}}), encoding='utf-8')
    (p / '.gitignore').write_text('build/\n', encoding='utf-8')
    ai.main(['--project', str(p), '--local', '--apply'])
    (p / '.auto' / 'queue.md').write_text('# my edited queue\n', encoding='utf-8')     # a person's edit must survive
    ai.main(['--project', str(p), '--remove'])                                          # preview: nothing changes
    assert (p / '.claude' / 'auto.json').exists()
    ai.main(['--project', str(p), '--remove', '--apply'])
    deny = settings_of(p)['permissions']['deny']
    assert deny == ['Bash(git push:*)', 'Bash(rm:*)']
    assert (p / '.gitignore').read_text(encoding='utf-8') == 'build/\n'
    assert not (p / '.claude' / 'auto.json').exists()
    assert (p / '.auto' / 'queue.md').read_text(encoding='utf-8') == '# my edited queue\n'
    assert not (p / '.auto' / 'init-manifest.json').exists()


def test_remove_deletes_settings_file_init_created(tmp_path):
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local', '--apply'])
    ai.main(['--project', str(p), '--remove', '--apply'])
    assert not (p / '.claude' / 'settings.json').exists() and not (p / '.claude' / 'auto.json').exists()
    assert not (p / '.auto' / 'queue.md').exists() and not (p / '.gitignore').exists() or (p / '.gitignore').read_text(encoding='utf-8') == ''


# ---------- preflight ----------

def test_runner_refuses_without_deny_rules(tmp_path):
    p = make_repo(tmp_path)
    ready(p)
    (p / '.claude' / 'settings.json').write_text(json.dumps({'permissions': {'deny': ['Bash(git push:*)']}}), encoding='utf-8')
    sh(p, 'commit', '-qam', 'weaker')
    with pytest.raises(ar.RunnerError) as e:
        ar.run(p, max_iterations=1, claude=lambda *a: (0, ''))
    msg = str(e.value)
    for need in ('git remote', 'git reset --hard', 'git clean', 'git checkout main', 'reading .env'):
        assert need in msg
    assert 'git push,' not in msg and not (tmp_path / 'proj-auto').exists()


def test_runner_refuses_without_settings_file_even_for_dry_run(tmp_path):
    p = make_repo(tmp_path)
    with pytest.raises(ar.RunnerError, match='Preflight refused'):
        ar.run(p, dry_run=True)


def test_runner_refuses_without_test_command_unless_check_only(tmp_path, capsys):
    p = make_repo(tmp_path)
    ready(p, test_command='')
    with pytest.raises(ar.RunnerError, match='test_command'):
        ar.run(p, dry_run=True)
    (p / '.claude' / 'auto.json').write_text(json.dumps({'check_only': True}), encoding='utf-8')
    assert ar.run(p, dry_run=True, allow_dirty=True) == 0
    assert 'unverified: no tests' in capsys.readouterr().out


def test_runner_refuses_when_there_is_no_commit(tmp_path):
    p = make_repo(tmp_path, commit=False)
    ready_files = p / '.claude'
    ready_files.mkdir()
    (ready_files / 'settings.json').write_text(json.dumps({'permissions': {'deny': safe.required_rules('main')}}), encoding='utf-8')
    (ready_files / 'auto.json').write_text(json.dumps({'test_command': GREEN}), encoding='utf-8')
    with pytest.raises(ar.RunnerError, match='no commit'):
        ar.run(p, dry_run=True)


def test_preflight_passes_on_a_ready_project_and_accepts_powershell_rules(tmp_path):
    p = make_repo(tmp_path)
    ready(p)
    cfg = ar.autocfg.load(p)
    assert safe.preflight(p, cfg, 'main') == []
    rules = [r.replace('Bash(', 'PowerShell(', 1) if r.startswith('Bash(') else r for r in safe.required_rules('main')]
    (p / '.claude' / 'settings.json').write_text(json.dumps({'permissions': {'deny': rules}}), encoding='utf-8')
    assert safe.preflight(p, cfg, 'main') == []


def test_master_repo_needs_a_master_rule(tmp_path):
    p = make_repo(tmp_path, branch='master')
    ready(p)                                           # writes rules for main only
    cfg = ar.autocfg.load(p)
    assert any('git checkout master' in x for x in safe.preflight(p, cfg, 'master'))


# ---------- a minimal CI workflow (decision record 0012, Phase 5) ----------

def test_apply_adds_a_ci_workflow_when_the_project_has_none(tmp_path, capsys):
    p = make_repo(tmp_path)
    (p / 'package.json').write_text(json.dumps({'scripts': {'test': 'jest'}}), encoding='utf-8')
    ai.main(['--project', str(p), '--local'])
    assert '.github/workflows/tests.yml: create' in capsys.readouterr().out and not (p / '.github').exists()
    ai.main(['--project', str(p), '--local', '--apply'])
    text = (p / '.github' / 'workflows' / 'tests.yml').read_text(encoding='utf-8')
    assert 'pull_request' in text and 'actions/setup-node@v4' in text and text.rstrip().endswith('- run: npm test')
    ai.main(['--project', str(p), '--remove', '--apply'])                 # unedited: init's remove takes it away
    assert not (p / '.github' / 'workflows' / 'tests.yml').exists()


def test_an_existing_workflow_or_no_tests_means_no_ci_file(tmp_path, capsys):
    p = make_repo(tmp_path)
    (p / 'tests').mkdir()
    (p / 'tests' / 'test_a.py').write_text('', encoding='utf-8')
    (p / '.github' / 'workflows').mkdir(parents=True)
    (p / '.github' / 'workflows' / 'ci.yaml').write_text('name: ci\n', encoding='utf-8')
    ai.main(['--project', str(p), '--local', '--apply'])
    names = sorted(f.name for f in (p / '.github' / 'workflows').iterdir())
    assert 'tests.yml' not in names and 'ci.yaml' in names        # release/version workflows are task #33's
    q = make_repo(tmp_path, name='empty')
    ai.main(['--project', str(q), '--local', '--apply'])
    assert not (q / '.github' / 'workflows' / 'tests.yml').exists()


@pytest.mark.parametrize('cmd,setup', [('python -m pytest -q', 'setup-python'), ('dotnet test', 'setup-dotnet'),
                                       ('go test ./...', 'setup-go'), ('cargo test', 'checkout')])
def test_ci_workflow_per_stack(cmd, setup):
    text = ai.ci_workflow(cmd)
    assert setup in text and ('- run: ' + cmd) in text
    assert ai.ci_workflow('make check') is None


# ---------- setup commits the files it wrote ----------

def git_out(cwd, *args):
    return subprocess.run(['git', '-C', str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def committed_files(p):
    return sorted(git_out(p, 'show', '--name-only', '--format=', 'HEAD').splitlines())


SETUP_FILES = ['.claude/auto.json', '.claude/settings.json', '.gitignore']


def with_origin(tmp_path, p):
    """A local bare repository as origin (no network), with main pushed to it."""
    origin = tmp_path / 'origin.git'
    subprocess.run(['git', 'init', '-q', '--bare', str(origin)], check=True, capture_output=True)
    sh(p, 'remote', 'add', 'origin', str(origin))
    sh(p, 'push', '-q', 'origin', 'main')
    sh(p, 'remote', 'set-head', 'origin', 'main')
    return origin


def written_files(p, skip=('README.md', 'notes.txt')):
    return sorted(f.relative_to(p).as_posix() for f in p.rglob('*') if f.is_file()
                  and f.relative_to(p).parts[0] not in ('.git', '.auto') and f.relative_to(p).as_posix() not in skip)


def test_apply_on_base_branch_commits_exactly_setups_files_on_a_setup_branch(tmp_path, capsys):
    p = make_repo(tmp_path)
    origin = with_origin(tmp_path, p)
    (p / 'notes.txt').write_text('mine', encoding='utf-8')               # unrelated dirty file
    assert ai.main(['--project', str(p), '--local', '--apply']) == 0
    out = capsys.readouterr().out
    branch = 'tester/acct-claude-cli/chore/auto-runner-setup'
    assert git_out(p, 'branch', '--show-current') == branch
    assert committed_files(p) == written_files(p) and set(SETUP_FILES) <= set(committed_files(p))
    assert git_out(p, 'log', '-1', '--format=%an|%ae|%s') == 'tester/acct-claude-cli|t@example.com|chore: set up auto-runner'
    assert git_out(p, 'rev-parse', 'main') == git_out(p, 'rev-parse', 'HEAD~1')     # main itself is untouched
    assert f'branch {branch}' in out and 'push it and open a pull request to main' in out
    status = git_out(p, 'status', '--porcelain').splitlines()
    assert [ln for ln in status if '.auto/' not in ln] == ['?? notes.txt']         # stays uncommitted (.auto/ is the runner's)
    (p / 'notes.txt').unlink()
    assert ar.leftovers(p, ar.autocfg.load(p)) == []
    assert git_out(origin, 'branch', '--list').split() == ['main']                   # nothing was pushed
    assert ai.main(['--project', str(p), '--local', '--apply']) == 0                 # again: nothing changed, no commit
    assert git_out(p, 'rev-list', '--count', 'HEAD') == '2'


def test_setup_branch_taken_gets_a_date_suffix(tmp_path):
    p = make_repo(tmp_path)
    sh(p, 'branch', 'tester/acct-claude-cli/chore/auto-runner-setup')
    ai.main(['--project', str(p), '--local', '--apply'])
    assert git_out(p, 'branch', '--show-current').startswith('tester/acct-claude-cli/chore/auto-runner-setup-20')


def test_apply_on_a_feature_branch_commits_there(tmp_path, capsys):
    p = make_repo(tmp_path)
    with_origin(tmp_path, p)
    sh(p, 'switch', '-q', '-c', 'feat/x')
    ai.main(['--project', str(p), '--local', '--apply', '--surface', 'desktop'])
    assert git_out(p, 'branch', '--show-current') == 'feat/x'
    assert committed_files(p) == written_files(p)
    assert git_out(p, 'log', '-1', '--format=%an') == 'tester/acct-claude-desktop'
    assert 'push it and open a pull request to main' in capsys.readouterr().out


def test_gitignore_dirty_before_setup_means_no_commit(tmp_path, capsys):
    p = make_repo(tmp_path)
    (p / '.gitignore').write_text('*.log\n', encoding='utf-8')
    sh(p, 'add', '.gitignore')
    sh(p, 'commit', '-q', '-m', 'ignore')
    (p / '.gitignore').write_text('*.log\nbuild/\n', encoding='utf-8')            # the person's own edit
    ai.main(['--project', str(p), '--local', '--apply'])
    out = capsys.readouterr().out
    assert 'Not committed' in out and '.gitignore' in out.split('Not committed', 1)[1].splitlines()[0]
    assert 'git commit -m "chore: set up auto-runner"' in out
    assert git_out(p, 'branch', '--show-current') == 'main' and git_out(p, 'rev-list', '--count', 'HEAD') == '2'


def test_no_commit_flag_leaves_files_uncommitted_and_prints_commands(tmp_path, capsys):
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local', '--apply', '--no-commit'])
    out = capsys.readouterr().out
    assert 'Not committed: --no-commit' in out
    assert 'git switch -c tester/acct-claude-cli/chore/auto-runner-setup' in out and 'git push -u origin' in out
    assert git_out(p, 'rev-list', '--count', 'HEAD') == '1' and git_out(p, 'branch', '--show-current') == 'main'
    assert '.claude/settings.json' in git_out(p, 'status', '--porcelain', '-uall')


def test_missing_identity_leaves_files_uncommitted(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv('AUTO_RUNNER_USER')
    p = make_repo(tmp_path)
    ai.main(['--project', str(p), '--local', '--apply'])
    out = capsys.readouterr().out
    assert 'Not committed: Set AUTO_RUNNER_USER' in out and 'git commit -m' in out
    assert git_out(p, 'rev-list', '--count', 'HEAD') == '1'


@pytest.mark.parametrize('state', ['no-commits', 'detached', 'not-git'])
def test_commit_setup_refuses_without_a_branch_to_commit_on(tmp_path, state):
    if state == 'not-git':
        p = tmp_path / 'plain'
        p.mkdir()
    else:
        p = make_repo(tmp_path, commit=state != 'no-commits')
        if state == 'detached':
            sh(p, 'switch', '-q', '--detach')
    (p / '.gitignore').write_text('x\n', encoding='utf-8')
    branch, reason = ai.commit_setup(p, 'main', ['.gitignore'])
    expected = {'no-commits': 'no commits', 'detached': 'detached', 'not-git': 'not a git'}[state]
    assert branch is None and expected in reason


def test_commit_setup_with_nothing_changed(tmp_path):
    p = make_repo(tmp_path)
    assert ai.commit_setup(p, 'main', ['README.md']) == (None, 'nothing changed.')


@pytest.mark.parametrize('cmd,run', [('.venv/bin/python -m pytest -q', 'python -m pytest -q'),
                                     ('.venv/Scripts/python.exe tests/run_all.py', 'python tests/run_all.py'),
                                     ('python run_tests.py', 'python run_tests.py')])
def test_ci_workflow_runs_venv_commands_with_plain_python(cmd, run):
    text = ai.ci_workflow(cmd)
    assert text.endswith(f'- run: {run}\n') and 'setup-python' in text and '.venv' not in text
    assert ai.pipelines_ci(cmd).endswith(f'- {run}\n')


def test_detection_reason_names_what_was_found(tmp_path):
    p = make_repo(tmp_path)
    (p / '.venv' / 'bin').mkdir(parents=True)
    (p / '.venv' / 'bin' / 'python').write_text('', encoding='utf-8')
    (p / 'run_tests.py').write_text('', encoding='utf-8')
    cmd, why = ai.detect_test_command(p)
    assert cmd == '.venv/bin/python run_tests.py' and 'run_tests.py' in why and '.venv/bin/python' in why


def test_apply_with_a_venv_shares_it_into_the_worktree(tmp_path, capsys):
    p = make_repo(tmp_path)
    (p / '.venv' / 'bin').mkdir(parents=True)
    (p / '.venv' / 'bin' / 'python').write_text('', encoding='utf-8')
    (p / 'tests').mkdir()
    (p / 'tests' / 'test_a.py').write_text('', encoding='utf-8')
    ai.main(['--project', str(p), '--local', '--apply'])
    cfg = json.loads((p / '.claude' / 'auto.json').read_text(encoding='utf-8'))
    assert cfg['share_dirs'] == ['.venv'] and cfg['test_command'] == '.venv/bin/python -m pytest -q'
    assert 'share_dirs: .venv' in capsys.readouterr().out
    assert (p / '.github' / 'workflows' / 'tests.yml').read_text(encoding='utf-8').endswith('- run: python -m pytest -q\n')
