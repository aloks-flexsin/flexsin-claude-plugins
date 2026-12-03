"""
Keep the watcher running (central task #31): a service definition that starts `autowatch.py` for one project when the
person signs in and starts it again when it fails.

    python autoservice.py status  --project DIR            # read-only: installed? running? where is the file?
    python autoservice.py install --project DIR [--apply]  # preview the file and the commands; --apply writes and starts it
    python autoservice.py remove  --project DIR [--apply]  # preview; --apply stops it and deletes the file
    python autoservice.py run     --project DIR            # the restart loop itself (what a Windows task will start)

- **Linux**: a systemd user unit `~/.config/systemd/user/<name>.service` with `Restart=on-failure` (`RestartSec=60`,
  at most 5 starts in 10 minutes). A clean stop (`.auto/STOP`, or Stop on the central page: the watcher exits 0) is not
  restarted, and neither is exit 2 (not started: another watcher already holds this checkout, or the setup is broken;
  `RestartPreventExitStatus=2`). Started with `systemctl --user enable --now`. To run it without being signed in, a
  person runs `loginctl enable-linger $USER` once; this tool never does.
- **macOS**: a launchd agent `~/Library/LaunchAgents/<name>.plist` with `KeepAlive` = `{SuccessfulExit: false}` (only
  a non-zero exit is restarted) and `ThrottleInterval` 60. Started with `launchctl bootstrap gui/<uid>`. launchd cannot
  skip exit 2, so a second watcher on the same checkout is retried once a minute and refuses each time (harmless).
- **Windows**: a Task Scheduler task from `~/AppData/Local/auto-runner/<name>.xml` (no WSL needed for the watcher) with a
  `LogonTrigger` for the signed-in user (`USERDOMAIN\\USERNAME`), `InteractiveToken` (it starts at sign-in and runs
  only while that person is signed in), `IgnoreNew` for a second start and no time limit. Its one action runs
  `pythonw.exe` (no console window; the Python in use when there is no `pythonw.exe` beside it) on
  `autoservice.py run --project DIR`, the restart loop: it runs the watcher by the systemd unit's rules (wait
  `RESTART_SEC` and start again after a failure, never after exit 0 or exit 2, give up after 5 starts in 10 minutes).
  Registered with `schtasks /Create /XML` and started with `schtasks /Run`; `remove` ends it (a task that is not
  running is fine) and deletes it.

The file runs this Python on this plugin's `autowatch.py` in the project folder and logs to `.auto/run/watch-service.log`.
The Linux and macOS files carry only `PATH` (so `claude` and `git` are found) and, when set, `AUTO_RUNNER_USER`, `AUTO_RUNNER_ACCOUNT` and
`CLAUDE_CONFIG_DIR`: never a token or any other variable. The central sign-in is read from its credentials file as usual.
A person who needs more variables (for example `GITHUB_TOKEN`) puts them in `~/.config/auto-runner/watch.env`, which the
Linux unit reads when it exists (`EnvironmentFile=-`); this tool never writes that file. The Windows task holds no
variable at all: it runs with the signed-in person's own environment.
`install` refuses to overwrite a different file it did not write (say `remove` first) and is a no-op when the file is
already current. Every command goes through `runner(argv)` and every path through `home`, so tests use fakes. Stdlib only.
"""
import argparse
import hashlib
import os
import plistlib
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path
from xml.sax.saxutils import escape

HERE = Path(__file__).resolve().parent
WATCH_SCRIPT = HERE / 'autowatch.py'
LOG_FILE = Path('.auto') / 'run' / 'watch-service.log'
ENV_FILE = '%h/.config/auto-runner/watch.env'
PASSED_ENV = ('AUTO_RUNNER_USER', 'AUTO_RUNNER_ACCOUNT', 'CLAUDE_CONFIG_DIR')
MARK = 'auto-runner watch service'                      # in every file this tool writes, so it never overwrites another
RESTART_SEC = 60
NOT_STARTED_EXIT = 2                                    # autowatch.py: not started (lock held, broken setup)
START_LIMIT_BURST = 5                                   # the same limits as the systemd unit
START_LIMIT_INTERVAL = 600


class ServiceError(Exception):
    pass


def kind_for(platform):
    if platform.startswith('linux'):
        return 'systemd'
    if platform == 'darwin':
        return 'launchd'
    if platform == 'win32':
        return 'schtasks'
    return None


def service_name(project):
    """Stable per checkout: the folder's name plus a short hash of its full path (two clones never share a name)."""
    project = Path(project).resolve()
    slug = re.sub(r'[^a-z0-9-]+', '-', project.name.lower()).strip('-') or 'project'
    digest = hashlib.sha256(str(project).encode('utf-8')).hexdigest()[:8]
    return f'auto-runner-watch-{slug[:40]}-{digest}'


def service_path(kind, home, name):
    home = Path(home)
    if kind == 'systemd':
        return home / '.config' / 'systemd' / 'user' / f'{name}.service'
    if kind == 'launchd':
        return home / 'Library' / 'LaunchAgents' / f'{name.replace("auto-runner-watch-", "com.flexsin.auto-runner.watch.")}.plist'
    if kind == 'schtasks':
        return home / 'AppData' / 'Local' / 'auto-runner' / f'{name}.xml'
    raise ServiceError('no service definition for this operating system')


def passed_env(env):
    """Only the variables the watcher needs and no secret: PATH plus the identity, when set."""
    out = {'PATH': env.get('PATH') or '/usr/local/bin:/usr/bin:/bin'}
    for k in PASSED_ENV:
        if env.get(k):
            out[k] = env[k]
    return out


def _systemd_quote(value):
    return '"' + value.replace('\\', '\\\\').replace('"', '\\"') + '"'


def render_systemd(project, python, env):
    project = Path(project).resolve()
    lines = [f'# {MARK} for {project} (written by autoservice.py; remove it with autoservice.py remove)',
             '[Unit]',
             f'Description=auto-runner watcher for {project.name}',
             'After=network-online.target',
             'StartLimitIntervalSec=600',
             'StartLimitBurst=5',
             '',
             '[Service]',
             'Type=simple',
             f'WorkingDirectory={project}',
             f'ExecStart={_systemd_quote(str(python))} {_systemd_quote(str(WATCH_SCRIPT))} --project {_systemd_quote(str(project))}']
    lines += [f'Environment={_systemd_quote(f"{k}={v}")}' for k, v in sorted(passed_env(env).items())]
    lines += [f'EnvironmentFile=-{ENV_FILE}',
              'Restart=on-failure',
              f'RestartSec={RESTART_SEC}',
              f'RestartPreventExitStatus={NOT_STARTED_EXIT}',
              f'StandardOutput=append:{project / LOG_FILE}',
              f'StandardError=append:{project / LOG_FILE}',
              '',
              '[Install]',
              'WantedBy=default.target',
              '']
    return '\n'.join(lines)


def render_launchd(project, python, env, label):
    project = Path(project).resolve()
    data = {'Label': label,
            'Comment': f'{MARK} for {project}',
            'ProgramArguments': [str(python), str(WATCH_SCRIPT), '--project', str(project)],
            'WorkingDirectory': str(project),
            'EnvironmentVariables': passed_env(env),
            'RunAtLoad': True,
            'KeepAlive': {'SuccessfulExit': False},
            'ThrottleInterval': RESTART_SEC,
            'StandardOutPath': str(project / LOG_FILE),
            'StandardErrorPath': str(project / LOG_FILE)}
    return plistlib.dumps(data).decode('utf-8')


def windows_user(env):
    """DOMAIN\\user of the signed-in person (the task's trigger and principal), or the user alone without a domain."""
    user, domain = env.get('USERNAME') or '', env.get('USERDOMAIN') or ''
    return f'{domain}\\{user}' if domain else user


def windowless_python(python):
    """pythonw.exe beside `python` when it exists (no console window), else `python` itself."""
    w = Path(python).with_name('pythonw.exe')
    return str(w) if w.is_file() else str(python)


def render_schtasks(project, python, env):
    """Task Scheduler XML: start `autoservice.py run` (the restart loop) at sign-in, only while signed in."""
    project = Path(project).resolve()
    user = escape(windows_user(env))
    args = escape(f'"{Path(__file__).resolve()}" run --project "{project}"')
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             f'<!-- {MARK} for {escape(str(project)).replace("--", "- -")} '
             '(written by autoservice.py; remove it with autoservice.py remove) -->',
             '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">',
             '  <RegistrationInfo>',
             f'    <Description>auto-runner watcher for {escape(project.name)}</Description>',
             '  </RegistrationInfo>',
             '  <Triggers>',
             '    <LogonTrigger>',
             '      <Enabled>true</Enabled>',
             f'      <UserId>{user}</UserId>',
             '    </LogonTrigger>',
             '  </Triggers>',
             '  <Principals>',
             '    <Principal id="Author">',
             f'      <UserId>{user}</UserId>',
             '      <LogonType>InteractiveToken</LogonType>',
             '      <RunLevel>LeastPrivilege</RunLevel>',
             '    </Principal>',
             '  </Principals>',
             '  <Settings>',
             '    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>',
             '    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>',
             '    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>',
             '    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>',
             '    <Enabled>true</Enabled>',
             '  </Settings>',
             '  <Actions Context="Author">',
             '    <Exec>',
             f'      <Command>{escape(windowless_python(python))}</Command>',
             f'      <Arguments>{args}</Arguments>',
             f'      <WorkingDirectory>{escape(str(project))}</WorkingDirectory>',
             '    </Exec>',
             '  </Actions>',
             '</Task>',
             '']
    return '\n'.join(lines)


def plan(project,platform=None, home=None, python=None, env=None, uid=None):
    """-> {'kind', 'name', 'path', 'text', 'start': [argv...], 'stop': [argv...]}. Reads nothing, writes nothing."""
    platform = platform or sys.platform
    env = os.environ if env is None else env
    kind = kind_for(platform)
    if kind is None:
        raise ServiceError('no service definition for this operating system')
    name = service_name(project)
    path = service_path(kind, home or Path.home(), name)
    python = python or sys.executable
    if kind == 'systemd':
        text = render_systemd(project, python, env)
        start = [['systemctl', '--user', 'daemon-reload'], ['systemctl', '--user', 'enable', '--now', f'{name}.service']]
        stop = [['systemctl', '--user', 'disable', '--now', f'{name}.service']]
    elif kind == 'schtasks':
        text = render_schtasks(project, python, env)
        start = [['schtasks', '/Create', '/TN', name, '/XML', str(path), '/F'], ['schtasks', '/Run', '/TN', name]]
        stop = [['schtasks', '/End', '/TN', name], ['schtasks', '/Delete', '/TN', name, '/F']]
    else:
        label = path.stem
        text = render_launchd(project, python, env, label)
        domain = f'gui/{os.getuid() if uid is None else uid}'
        start = [['launchctl', 'bootstrap', domain, str(path)]]
        stop = [['launchctl', 'bootout', f'{domain}/{label}']]
    return {'kind': kind, 'name': name, 'path': path, 'text': text, 'start': start, 'stop': stop}


def default_runner(argv):
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        return r.returncode, (r.stdout + r.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, str(e)


def _ours(text):
    return text is not None and MARK in text


def _read(path):
    try:
        return Path(path).read_text(encoding='utf-8')
    except OSError:
        return None


def status(p, runner=default_runner):
    """-> {'installed', 'current', 'running', 'path', 'detail'}. `current`: the file on disk is what install would write."""
    text = _read(p['path'])
    out = {'installed': _ours(text), 'current': text == p['text'], 'running': False, 'path': str(p['path']), 'detail': ''}
    if text is not None and not out['installed']:
        out['detail'] = 'a file this tool did not write is at that path'
    if not out['installed']:
        return out
    if p['kind'] == 'systemd':
        code, said = runner(['systemctl', '--user', 'is-active', f'{p["name"]}.service'])
        out['running'], out['detail'] = code == 0 and said.splitlines()[-1:] == ['active'], said
    elif p['kind'] == 'schtasks':
        code, said = runner(['schtasks', '/Query', '/TN', p['name'], '/FO', 'LIST'])
        out['running'] = code == 0 and re.search(r'^\s*Status:\s*Running\s*$', said, re.M) is not None
        out['detail'] = said.splitlines()[0] if said else ''
    else:
        code, said = runner(['launchctl', 'print', p['stop'][0][2]])
        out['running'], out['detail'] = code == 0 and 'state = running' in said, said.splitlines()[0] if said else ''
    return out


def install(p, runner=default_runner, project=None):
    """Write the file (unless it is already current) and start it. -> list of lines saying what was done."""
    text = _read(p['path'])
    if text is not None and not _ours(text):
        raise ServiceError(f'{p["path"]} exists and was not written by autoservice.py: not overwritten')
    done = []
    if text != p['text']:
        Path(p['path']).parent.mkdir(parents=True, exist_ok=True)
        Path(p['path']).write_text(p['text'], encoding='utf-8')
        done.append(f'wrote {p["path"]}')
    else:
        done.append(f'{p["path"]} is already current')
    if project is not None:
        (Path(project) / LOG_FILE).parent.mkdir(parents=True, exist_ok=True)
    for argv in p['start']:
        code, said = runner(argv)
        if code != 0 and not (p['kind'] == 'launchd' and 'already' in said.lower()):
            raise ServiceError(f'`{shlex.join(argv)}` failed ({code}): {said}')
        done.append(f'ran {shlex.join(argv)}')
    return done


def remove(p, runner=default_runner):
    text = _read(p['path'])
    if text is None:
        return [f'nothing installed at {p["path"]}']
    if not _ours(text):
        raise ServiceError(f'{p["path"]} was not written by autoservice.py: left alone')
    done = []
    for argv in p['stop']:
        code, said = runner(argv)
        if code != 0 and argv[:2] == ['schtasks', '/End']:    # the task was not running: nothing to end
            done.append(f'ran {shlex.join(argv)} (not running)')
            continue
        done.append(f'ran {shlex.join(argv)}' + ('' if code == 0 else f' (exit {code}: {said})'))
    Path(p['path']).unlink()
    done.append(f'deleted {p["path"]}')
    return done


def _log(log_path, line):
    try:
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write(f'{time.strftime("%Y-%m-%d %H:%M:%S")} autoservice: {line}\n')
    except OSError:
        pass


def default_spawn(argv, log_path):
    """Run the watcher to its end, stdout and stderr appended to `log_path`; no console window on Windows."""
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    extra = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {}
    try:
        with open(log_path, 'ab') as log:
            return subprocess.run(argv, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                  **extra).returncode
    except OSError as e:
        _log(log_path, f'could not start the watcher: {e}')
        return 127


def keep_running(project, python=None, spawn=None, sleep=None, clock=None):
    """Start the watcher for `project` and start it again after a failure, like the systemd unit: return on exit 0 (a
    clean stop) or NOT_STARTED_EXIT; otherwise wait RESTART_SEC and start again, giving up after START_LIMIT_BURST
    starts within START_LIMIT_INTERVAL seconds. `spawn(argv, log_path) -> exit code`. -> the last exit code."""
    project = Path(project).resolve()
    python, spawn = python or sys.executable, spawn or default_spawn
    sleep, clock = sleep or time.sleep, clock or time.monotonic
    log_path = project / LOG_FILE
    argv = [str(python), str(WATCH_SCRIPT), '--project', str(project)]
    starts = []
    while True:
        starts.append(clock())
        code = spawn(argv, log_path)
        if code in (0, NOT_STARTED_EXIT):
            return code
        now = clock()
        recent = [t for t in starts if now - t < START_LIMIT_INTERVAL]
        if len(recent) >= START_LIMIT_BURST:
            _log(log_path, f'the watcher failed {len(recent)} times within {START_LIMIT_INTERVAL} s '
                           f'(last exit {code}); not starting it again')
            return code
        _log(log_path, f'the watcher exited {code}; starting it again in {RESTART_SEC} s')
        sleep(RESTART_SEC)


def describe(p):
    lines = [f'{p["kind"]} service {p["name"]}', f'file: {p["path"]}', '--- file ---', p['text'].rstrip(), '--- end ---']
    lines += [f'would run: {shlex.join(a)}' for a in p['start']]
    if p['kind'] == 'systemd':
        lines.append('to keep it running while you are signed out, run once yourself: loginctl enable-linger $USER')
    if p['kind'] == 'schtasks':
        lines.append('it starts when you sign in to Windows and runs only while you are signed in')
    return '\n'.join(lines)


def main(argv=None, runner=default_runner, platform=None, home=None, env=None, spawn=None, sleep=None, clock=None):
    ap = argparse.ArgumentParser(prog='autoservice.py', description=__doc__.strip().splitlines()[0])
    ap.add_argument('cmd', choices=('status', 'install', 'remove', 'run'))
    ap.add_argument('--project', default=os.environ.get('CLAUDE_PROJECT_DIR') or '.')
    ap.add_argument('--apply', action='store_true', help='install/remove: do it (without it, preview only)')
    a = ap.parse_args(argv)
    _load('autorunner_safe', 'autosafe.py').retiring('the watcher service (autoservice.py)', env=env)
    if a.cmd == 'run':                                  # the restart loop itself: needs no service definition
        return keep_running(a.project, spawn=spawn, sleep=sleep, clock=clock)
    try:
        p = plan(a.project, platform=platform, home=home, env=env)
        if a.cmd == 'status':
            s = status(p, runner)
            state = ('running' if s['running'] else 'installed, not running') if s['installed'] else 'not installed'
            print(f'watch service: {state} ({s["path"]})' + ('' if s['current'] or not s['installed'] else
                                                            '; the file is out of date: run install --apply again'))
            if s['detail'] and not s['running']:
                print(f'  {s["detail"]}')
            return 0 if s['running'] else 1
        if a.cmd == 'install':
            if not a.apply:
                print(describe(p))
                print('Preview only: add --apply to write the file and start the watcher.')
                return 0
            for line in install(p, runner, a.project):
                print(line)
            print('The watcher now starts again by itself after a failure. Stop it for good with .auto/STOP or '
                  '`autoservice.py remove --apply`.')
            return 0
        if not a.apply:
            print(f'would stop and delete {p["path"]}' if _read(p['path']) is not None else f'nothing installed at {p["path"]}')
            return 0
        for line in remove(p, runner):
            print(line)
        return 0
    except ServiceError as e:
        print(f'Not done: {e}')
        return 2


def _load(name, file):
    import importlib.util
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


if __name__ == '__main__':
    _load('autorunner_safe', 'autosafe.py').utf8_console()
    sys.exit(main())
