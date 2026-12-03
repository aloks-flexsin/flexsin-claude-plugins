"""auto-runner plugin: the watcher, its service and computer sign-in are being retired (MCP pivot, phase 3). For one
release they still work, but say so on stderr and point to `/loop /mcp__flexsin-central__work`; the commands that drive
the watcher say so first."""
import importlib.util
import io
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / 'auto-runner'
LOOP = '/loop /mcp__flexsin-central__work'


def load(name, file):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / 'bin' / file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_the_notice_names_what_goes_and_what_replaces_it():
    safe = load('autorunner_safe', 'autosafe.py')
    out = io.StringIO()
    text = safe.retiring('the watcher', env={}, stream=out)
    assert out.getvalue().strip() == text and 'the watcher is being retired' in text and LOOP in text
    assert safe.RETIRING_QUIET_ENV in text


def test_the_notice_can_be_silenced():
    safe = load('autorunner_safe', 'autosafe.py')
    out = io.StringIO()
    assert safe.retiring('the watcher', env={safe.RETIRING_QUIET_ENV: '1'}, stream=out) == ''
    assert out.getvalue() == ''


def test_the_service_command_prints_the_notice_on_stderr(capsys, tmp_path):
    service = load('autorunner_service', 'autoservice.py')
    env = {'PATH': '/usr/bin', 'AUTO_RUNNER_USER': 'alok', 'AUTO_RUNNER_ACCOUNT': 'bhawish', 'HOME': str(tmp_path)}
    service.main(['install', '--project', str(tmp_path)], lambda argv: (0, ''), 'linux', tmp_path / 'home', env)
    err = capsys.readouterr().err
    assert 'watcher service' in err and LOOP in err


def test_the_watcher_commands_say_they_are_being_retired():
    for name in ('start.md', 'stop.md', 'tick.md'):
        body = (ROOT / 'commands' / name).read_text(encoding='utf-8')
        head = body.split('\n---\n', 1)[0]
        assert 'description: (Being retired: use ' + LOOP + ')' in head, name
        assert '**Being retired.**' in body and LOOP in body, name
