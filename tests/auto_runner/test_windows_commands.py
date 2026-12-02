"""shell_command: a venv path as the test command's first token works on Windows."""
import subprocess

from tests.auto_runner.test_runner import GREEN, ar, fake_agent, project, set_cfg  # noqa: F401  (project is a fixture)


def test_venv_path_converted_and_quoted_on_windows():
    got = ar.shell_command('.venv/Scripts/python.exe tests/run_all.py', windows=True)
    assert got == '".venv\\Scripts\\python.exe" tests/run_all.py'


def test_plain_command_unchanged_on_windows():
    assert ar.shell_command('python -m pytest -q', windows=True) == 'python -m pytest -q'


def test_quoted_first_token_unchanged_on_windows():
    cmd = '".venv/Scripts/python.exe" tests/run_all.py'
    assert ar.shell_command(cmd, windows=True) == cmd


def test_any_command_unchanged_elsewhere():
    for cmd in ('.venv/Scripts/python.exe tests/run_all.py', 'python -m pytest -q', ''):
        assert ar.shell_command(cmd, windows=False) == cmd


def test_default_follows_os_name(monkeypatch):
    monkeypatch.setattr(ar.os, 'name', 'nt')
    assert ar.shell_command('a/b.exe x') == '"a\\b.exe" x'
    monkeypatch.setattr(ar.os, 'name', 'posix')
    assert ar.shell_command('a/b.exe x') == 'a/b.exe x'


def test_run_tests_passes_converted_command(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cmd, **kw):
        seen['cmd'] = cmd
        return subprocess.CompletedProcess(cmd, 0, stdout='ok', stderr='')

    monkeypatch.setattr(ar.os, 'name', 'nt')
    monkeypatch.setattr(ar.subprocess, 'run', fake_run)
    monkeypatch.setattr(ar, 'child_env', lambda: {})
    code, out = ar.run_tests('.venv/Scripts/python.exe tests/run_all.py', tmp_path)
    assert (code, out) == (0, 'ok')
    assert seen['cmd'] == '".venv\\Scripts\\python.exe" tests/run_all.py'


# The agent may run the per-item test command, and the prompt tells it not to chain commands (Z2).
def _allowed(cmd):
    return cmd[cmd.index('--allowedTools') + 1:cmd.index('--disallowedTools')]


def test_agent_may_run_the_item_test_command(project):  # noqa: F811
    calls = []
    set_cfg(project, test_command=GREEN, item_test_command='python -m pytest -q {tests}')
    ar.run(project, max_iterations=1, claude=fake_agent(calls=calls))
    allowed = _allowed(calls[0])
    assert allowed.count(f'Bash({GREEN}:*)') == 1
    assert allowed.count('Bash(python -m pytest -q:*)') == 1


def test_allowed_tools_with_both_commands():
    cfg = {'test_command': 'python tests/run_all.py', 'item_test_command': 'python -m pytest -q {tests}'}
    allowed = ar.agent_allowed_tools(cfg)
    assert allowed.count('Bash(python tests/run_all.py:*)') == 1
    assert allowed.count('Bash(python -m pytest -q:*)') == 1
    assert allowed[:2] == ar.BASE_ALLOWED


def test_allowed_tools_once_when_the_commands_are_equal():
    for item in ('python -m pytest -q {tests}', 'python -m pytest -q'):
        allowed = ar.agent_allowed_tools({'test_command': 'python -m pytest -q', 'item_test_command': item})
        assert allowed == ar.BASE_ALLOWED + ['Bash(python -m pytest -q:*)']


def test_allowed_tools_item_command_without_placeholder_and_unset():
    allowed = ar.agent_allowed_tools({'test_command': 'npm test', 'item_test_command': 'npx jest'})
    assert allowed == ar.BASE_ALLOWED + ['Bash(npm test:*)', 'Bash(npx jest:*)']
    assert ar.agent_allowed_tools({'test_command': 'npm test'}) == ar.BASE_ALLOWED + ['Bash(npm test:*)']
    assert ar.agent_allowed_tools({'test_command': '', 'check_command': 'ruff check'}) == \
        ar.BASE_ALLOWED + ['Bash(ruff check:*)']


def test_prompt_has_the_no_chaining_sentence_only_with_tests():
    cfg = {'test_command': 'npm test', 'check_only': False, 'queue_file': '.auto/queue.md', 'rules_files': ['RULES.md']}
    assert ar.NO_CHAINING in ar.build_prompt(cfg, '.auto/queue.md', 'B7')
    assert ar.NO_CHAINING not in ar.build_prompt({**cfg, 'check_only': True}, '.auto/queue.md', 'B7')
    assert ar.NO_CHAINING not in ar.build_prompt({**cfg, 'test_command': ''}, '.auto/queue.md', 'B7')


def test_allowed_tools_follow_the_per_item_command_in_effect():
    cfg = {'test_command': 'python tests/run_all.py', 'check_command': '', 'item_test_command': 'off'}
    assert ar.agent_allowed_tools(cfg) == ar.BASE_ALLOWED + ['Bash(python tests/run_all.py:*)']
    derived = {'test_command': 'python -m pytest -q', 'check_command': '', 'item_test_command': ''}
    assert ar.agent_allowed_tools(derived) == ar.BASE_ALLOWED + ['Bash(python -m pytest -q:*)']
