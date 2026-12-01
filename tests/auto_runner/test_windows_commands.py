"""shell_command: a venv path as the test command's first token works on Windows."""
import subprocess

from tests.auto_runner.test_runner import ar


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
