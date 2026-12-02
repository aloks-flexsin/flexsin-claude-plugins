"""auto-runner plugin: the watch service (central task #31). A systemd unit or launchd agent that starts the watcher again
after a failure, never after a clean stop, carrying no secret. Fake home folders and a fake command runner only."""
import importlib.util
import plistlib
import sys
from pathlib import Path

import pytest

BIN = Path(__file__).resolve().parent.parent.parent / 'auto-runner' / 'bin'
spec = importlib.util.spec_from_file_location('autorunner_service_t', BIN / 'autoservice.py')
sv = importlib.util.module_from_spec(spec)
sys.modules['autorunner_service_t'] = sv
spec.loader.exec_module(sv)

ENV = {'PATH': '/home/a/.local/bin:/usr/bin', 'AUTO_RUNNER_USER': 'alok', 'AUTO_RUNNER_ACCOUNT': 'bhawish',
       'GITHUB_TOKEN': 'ghp_secret_value', 'AUTO_CENTRAL_TOKEN': 'arp_secret', 'HOME': '/home/a'}


class Runner:
    def __init__(self, replies=None):
        self.calls, self.replies = [], dict(replies or {})

    def __call__(self, argv):
        self.calls.append(argv)
        return self.replies.get(tuple(argv[:3]), (0, ''))


@pytest.fixture
def project(tmp_path):
    p = tmp_path / 'My Project'
    p.mkdir()
    return p


def linux(project, tmp_path, env=ENV):
    return sv.plan(project, platform='linux', home=tmp_path / 'home', python='/usr/bin/python3', env=env)


def mac(project, tmp_path):
    return sv.plan(project, platform='darwin', home=tmp_path / 'home', python='/usr/bin/python3', env=ENV, uid=501)


def test_systemd_unit_restarts_only_on_failure_and_never_a_watcher_that_could_not_start(project, tmp_path):
    p = linux(project, tmp_path)
    assert p['path'] == tmp_path / 'home' / '.config' / 'systemd' / 'user' / (p['name'] + '.service')
    text = p['text']
    assert 'Restart=on-failure' in text and 'Restart=always' not in text
    assert 'RestartPreventExitStatus=2' in text and 'RestartSec=60' in text and 'StartLimitBurst=5' in text
    assert f'WorkingDirectory={project.resolve()}' in text
    assert f'{sv._systemd_quote(str(BIN / "autowatch.py"))} --project {sv._systemd_quote(str(project.resolve()))}' in text
    assert '"/usr/bin/python3"' in text
    assert 'EnvironmentFile=-%h/.config/auto-runner/watch.env' in text
    assert 'WantedBy=default.target' in text and sv.MARK in text


def test_no_secret_reaches_the_file_only_path_and_the_identity(project, tmp_path):
    for p in (linux(project, tmp_path), mac(project, tmp_path)):
        assert 'ghp_secret_value' not in p['text'] and 'arp_secret' not in p['text'] and 'GITHUB_TOKEN' not in p['text']
        assert 'AUTO_RUNNER_USER' in p['text'] and 'bhawish' in p['text'] and '/home/a/.local/bin' in p['text']
    bare = linux(project, tmp_path, env={})
    assert 'AUTO_RUNNER_USER' not in bare['text'] and 'PATH=/usr/local/bin:/usr/bin:/bin' in bare['text']


def test_launchd_agent_keeps_alive_only_after_a_non_zero_exit(project, tmp_path):
    p = mac(project, tmp_path)
    assert p['path'].parent == tmp_path / 'home' / 'Library' / 'LaunchAgents' and p['path'].suffix == '.plist'
    data = plistlib.loads(p['text'].encode('utf-8'))
    assert data['KeepAlive'] == {'SuccessfulExit': False} and data['ThrottleInterval'] == 60 and data['RunAtLoad']
    assert data['ProgramArguments'] == ['/usr/bin/python3', str(BIN / 'autowatch.py'), '--project', str(project.resolve())]
    assert data['Label'] == p['path'].stem and data['StandardOutPath'].endswith('watch-service.log')
    assert p['start'] == [['launchctl', 'bootstrap', 'gui/501', str(p['path'])]]


def test_name_is_stable_per_checkout_and_differs_between_clones(project, tmp_path):
    other = tmp_path / 'b' / 'My Project'
    other.mkdir(parents=True)
    assert sv.service_name(project) == sv.service_name(project)
    assert sv.service_name(project) != sv.service_name(other)
    assert sv.service_name(project).startswith('auto-runner-watch-my-project-')


def test_an_unsupported_platform_is_refused_with_a_reason(project, tmp_path):
    with pytest.raises(sv.ServiceError, match='no service definition for this operating system'):
        sv.plan(project, platform='sunos5', home=tmp_path, env=ENV)
    with pytest.raises(sv.ServiceError, match='no service definition for this operating system'):
        sv.service_path(None, tmp_path, 'x')


WIN_ENV = {'PATH': r'C:\Windows', 'USERDOMAIN': 'DOM', 'USERNAME': 'me', 'GITHUB_TOKEN': 'ghp_secret_value'}
TASK_NS = '{http://schemas.microsoft.com/windows/2004/02/mit/task}'


def windows(project, tmp_path, python='C:/Python312/python.exe', env=WIN_ENV):
    return sv.plan(project, platform='win32', home=tmp_path / 'home', python=python, env=env)


def test_windows_task_starts_the_restart_loop_at_sign_in_for_this_user(project, tmp_path):
    import xml.etree.ElementTree as ET
    p = windows(project, tmp_path)
    assert p['kind'] == 'schtasks'
    assert p['path'] == tmp_path / 'home' / 'AppData' / 'Local' / 'auto-runner' / (p['name'] + '.xml')
    assert p['text'].startswith('<?xml version="1.0" encoding="UTF-8"?>') and sv.MARK in p['text']
    assert 'ghp_secret_value' not in p['text']
    root = ET.fromstring(p['text'].encode('utf-8'))
    assert root.find(f'{TASK_NS}Triggers/{TASK_NS}LogonTrigger/{TASK_NS}UserId').text == 'DOM\\me'
    principal = root.find(f'{TASK_NS}Principals/{TASK_NS}Principal')
    assert principal.find(f'{TASK_NS}UserId').text == 'DOM\\me'
    assert principal.find(f'{TASK_NS}LogonType').text == 'InteractiveToken'
    settings = root.find(f'{TASK_NS}Settings')
    assert settings.find(f'{TASK_NS}MultipleInstancesPolicy').text == 'IgnoreNew'
    assert settings.find(f'{TASK_NS}ExecutionTimeLimit').text == 'PT0S'
    assert settings.find(f'{TASK_NS}DisallowStartIfOnBatteries').text == 'false'
    execs = root.findall(f'{TASK_NS}Actions/{TASK_NS}Exec')
    assert len(execs) == 1
    args = execs[0].find(f'{TASK_NS}Arguments').text
    assert 'run --project' in args and f'"{BIN / "autoservice.py"}"' in args and f'"{project.resolve()}"' in args
    assert execs[0].find(f'{TASK_NS}Command').text == 'C:/Python312/python.exe'
    assert execs[0].find(f'{TASK_NS}WorkingDirectory').text == str(project.resolve())
    assert p['start'] == [['schtasks', '/Create', '/TN', p['name'], '/XML', str(p['path']), '/F'],
                          ['schtasks', '/Run', '/TN', p['name']]]
    assert p['stop'] == [['schtasks', '/End', '/TN', p['name']], ['schtasks', '/Delete', '/TN', p['name'], '/F']]


def test_windows_user_without_a_domain(project, tmp_path):
    assert sv.windows_user({'USERNAME': 'me'}) == 'me'
    assert '<UserId>me</UserId>' in windows(project, tmp_path, env={'USERNAME': 'me'})['text']


def test_windows_task_prefers_pythonw_beside_the_python_in_use(project, tmp_path):
    folder = tmp_path / 'py'
    folder.mkdir()
    (folder / 'python.exe').write_text('')
    assert f'<Command>{folder / "python.exe"}</Command>' in windows(project, tmp_path, str(folder / 'python.exe'))['text']
    (folder / 'pythonw.exe').write_text('')
    assert f'<Command>{folder / "pythonw.exe"}</Command>' in windows(project, tmp_path, str(folder / 'python.exe'))['text']


def test_windows_install_status_and_remove(project, tmp_path):
    p, run = windows(project, tmp_path), Runner()
    sv.install(p, run, project)
    assert p['path'].read_text(encoding='utf-8') == p['text']
    assert [c[1] for c in run.calls] == ['/Create', '/Run']
    query = ('schtasks', '/Query', '/TN')
    running = 'Folder: \\\nTaskName:                             \\x\nStatus:                               Running\n'
    assert sv.status(p, Runner({query: (0, running)}))['running']
    assert not sv.status(p, Runner({query: (0, running.replace('Running', 'Ready'))}))['running']
    assert not sv.status(p, Runner({query: (1, 'ERROR: The system cannot find the file specified.')}))['running']
    run = Runner({('schtasks', '/End', '/TN'): (1, 'ERROR: The task is not running.')})
    done = sv.remove(p, run)
    assert [c[1] for c in run.calls] == ['/End', '/Delete'] and not p['path'].exists()
    assert 'not running' in done[0] and done[-1].startswith('deleted ')


def test_windows_never_overwrites_a_file_it_did_not_write(project, tmp_path):
    p = windows(project, tmp_path)
    p['path'].parent.mkdir(parents=True)
    p['path'].write_text('<Task/>', encoding='utf-8')
    with pytest.raises(sv.ServiceError, match='not overwritten'):
        sv.install(p, Runner())
    assert p['path'].read_text(encoding='utf-8') == '<Task/>'


def test_windows_preview_says_it_runs_only_while_signed_in(project, tmp_path, capsys):
    run = Runner()
    assert sv.main(['install', '--project', str(project)], run, 'win32', tmp_path / 'home', WIN_ENV) == 0
    out = capsys.readouterr().out
    assert 'sign in' in out and 'only while you are signed in' in out and 'schtasks /Create' in out
    assert run.calls == []


def test_install_writes_starts_and_a_second_install_changes_nothing(project, tmp_path):
    p, run = linux(project, tmp_path), Runner()
    done = sv.install(p, run, project)
    assert p['path'].read_text(encoding='utf-8') == p['text'] and done[0].startswith('wrote ')
    assert run.calls == [['systemctl', '--user', 'daemon-reload'], ['systemctl', '--user', 'enable', '--now', p['name'] + '.service']]
    assert (project / '.auto' / 'run').is_dir()
    again = sv.install(p, Runner(), project)
    assert 'already current' in again[0]


def test_install_never_overwrites_a_file_it_did_not_write(project, tmp_path):
    p = linux(project, tmp_path)
    p['path'].parent.mkdir(parents=True)
    p['path'].write_text('[Service]\nExecStart=/bin/true\n', encoding='utf-8')
    with pytest.raises(sv.ServiceError, match='not overwritten'):
        sv.install(p, Runner())
    with pytest.raises(sv.ServiceError, match='left alone'):
        sv.remove(p, Runner())
    assert p['path'].read_text(encoding='utf-8') == '[Service]\nExecStart=/bin/true\n'


def test_a_failed_start_is_reported(project, tmp_path):
    p = linux(project, tmp_path)
    run = Runner({('systemctl', '--user', 'enable'): (1, 'Failed to connect to bus')})
    with pytest.raises(sv.ServiceError, match='Failed to connect to bus'):
        sv.install(p, run)


def test_status_reports_not_installed_installed_and_running(project, tmp_path):
    p = linux(project, tmp_path)
    s = sv.status(p, Runner())
    assert not s['installed'] and not s['running']
    sv.install(p, Runner(), project)
    s = sv.status(p, Runner({('systemctl', '--user', 'is-active'): (3, 'inactive')}))
    assert s['installed'] and s['current'] and not s['running']
    assert sv.status(p, Runner({('systemctl', '--user', 'is-active'): (0, 'active')}))['running']
    p['path'].write_text(p['text'] + '# edited\n', encoding='utf-8')
    assert not sv.status(p, Runner())['current']


def test_remove_stops_and_deletes(project, tmp_path):
    p = linux(project, tmp_path)
    sv.install(p, Runner(), project)
    run = Runner()
    done = sv.remove(p, run)
    assert run.calls == [['systemctl', '--user', 'disable', '--now', p['name'] + '.service']]
    assert not p['path'].exists() and done[-1].startswith('deleted ')
    assert sv.remove(p, Runner()) == [f'nothing installed at {p["path"]}']


def test_cli_previews_without_apply_and_exit_codes(project, tmp_path, capsys):
    home = tmp_path / 'home'
    run = Runner()
    assert sv.main(['install', '--project', str(project)], run, 'linux', home, ENV) == 0
    out = capsys.readouterr().out
    assert 'Preview only' in out and 'Restart=on-failure' in out and 'loginctl enable-linger' in out
    assert run.calls == [] and not list(home.rglob('*.service'))
    assert sv.main(['status', '--project', str(project)], run, 'linux', home, ENV) == 1
    assert 'not installed' in capsys.readouterr().out
    assert sv.main(['install', '--project', str(project), '--apply'], run, 'linux', home, ENV) == 0
    assert sv.main(['status', '--project', str(project)], Runner({('systemctl', '--user', 'is-active'): (0, 'active')}),
                   'linux', home, ENV) == 0
    assert 'watch service: running' in capsys.readouterr().out
    assert sv.main(['status', '--project', str(project)], run, 'sunos5', home, ENV) == 2


class Spawn:
    """Fake watcher starts: returns the given exit codes in turn and moves the fake clock on by `step` each start."""
    def __init__(self, codes, clock=None, step=0):
        self.codes, self.calls, self.clock, self.step = list(codes), [], clock, step

    def __call__(self, argv, log_path):
        self.calls.append((argv, log_path))
        if self.clock is not None:
            self.clock.t += self.step
        return self.codes.pop(0)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def loop(project, codes, step=0, sleep_adds=0):
    clock, slept = Clock(), []

    def sleep(s):
        slept.append(s)
        clock.t += sleep_adds

    spawn = Spawn(codes, clock, step)
    code = sv.keep_running(project, python='/usr/bin/python3', spawn=spawn, sleep=sleep, clock=clock)
    return code, spawn, slept


def test_run_stops_after_a_clean_exit_or_a_watcher_that_could_not_start(project):
    for exit_code in (0, 2):
        code, spawn, slept = loop(project, [exit_code])
        assert code == exit_code and len(spawn.calls) == 1 and slept == []
    argv, log_path = spawn.calls[0]
    assert argv == ['/usr/bin/python3', str(sv.WATCH_SCRIPT), '--project', str(project.resolve())]
    assert log_path == project.resolve() / '.auto' / 'run' / 'watch-service.log'


def test_run_restarts_after_a_failure_waiting_a_minute(project):
    code, spawn, slept = loop(project, [1, 1, 0])
    assert code == 0 and len(spawn.calls) == 3 and slept == [60, 60]
    assert 'starting it again in 60 s' in (project / '.auto' / 'run' / 'watch-service.log').read_text()


def test_run_gives_up_after_five_starts_in_ten_minutes(project):
    code, spawn, slept = loop(project, [1, 1, 1, 1, 1, 1], sleep_adds=60)
    assert code == 1 and len(spawn.calls) == 5 and len(slept) == 4
    assert 'not starting it again' in (project / '.auto' / 'run' / 'watch-service.log').read_text()


def test_run_keeps_restarting_failures_spread_over_more_than_ten_minutes(project):
    code, spawn, slept = loop(project, [1] * 9 + [0], sleep_adds=200)
    assert code == 0 and len(spawn.calls) == 10 and len(slept) == 9


def test_cli_run_starts_the_loop_without_a_service_plan(project, tmp_path):
    spawn, slept = Spawn([1, 0]), []
    code = sv.main(['run', '--project', str(project)], Runner(), 'win32', tmp_path / 'home', ENV,
                   spawn=spawn, sleep=slept.append, clock=Clock())
    assert code == 0 and len(spawn.calls) == 2 and slept == [60]
    assert spawn.calls[0][0][1:] == [str(sv.WATCH_SCRIPT), '--project', str(project.resolve())]
