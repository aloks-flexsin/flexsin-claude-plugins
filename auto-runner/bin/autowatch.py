"""
Watch mode, the loop (decision record 0009): take this person's central tasks one after another, without a person at
the terminal.

    python autowatch.py [--project DIR]

Each step:
1. Stops when `.auto/STOP` exists (checked before every claim and while waiting; the file is left for the person to
   delete, so a second watcher started by mistake stops too).
2. Resumes a waiting request first: when the first of `auto_run.pending_requests` (task folders by number, then the
   others by name) is a `task-<N>-...` folder whose `task.json` claim is the one in `.auto/run/tasks/<N>.json`, the
   claim is checked (`autotasks.check_claim`, heartbeat `queued`) and the request is built again without a new claim
   (no `autotasks.start`, no `take_next`). A lost claim (409) drops the claim file and the folder and the step claims as
   below; any other refusal or an unreachable service fails the step (the loop waits one poll).
   Otherwise it claims the next task (`autotasks.take_next`). The service says what to do with it:
   - `plan`: the headless planner (`autoplan.plan`) plans it and posts the plan; it then waits for approval on the page.
   - `build`: the approved task becomes a request folder (`autotasks.start`) and the runner works it
     (`auto_run.run(..., enqueue=<slug>)`), which beats the claim and reports the task done or stopped itself.
3. Reports: one line on stdout and the step's outcome under `last` in `.auto/run/watch.json`. A build that exited 0
   but left `.auto/pending/<slug>/` in place only waited (an earlier branch is not merged yet): its outcome is `ok`
   and `waiting`, the line says "waiting", the heartbeat is `waiting_for_merge` and the loop waits one poll. A build
   that exited non-zero, hit the usage limit or raised keeps its failed outcome and pause, pending or not.
When there is nothing to do it writes the local heartbeat `.auto/run/watch.json` (`state`, `at`, `last`) and waits
`watch.poll_seconds` (default 300). A failed step (planner refused, a build that stopped or crashed, the service
unreachable) is reported and the loop waits one poll before the next claim: one failed task never ends the loop.

Guardrails:
- Daily spend: every `claude -p` the watcher starts (planner, spec check and builds) adds its `total_cost_usd` (from the
  CLI, never estimated) to `.auto/run/spend-<local date of this computer>.json`. Before each claim, when the day's spend
  has reached `watch.daily_budget_usd` (default 20), the loop pauses until local midnight. A step that has started
  finishes: a plan is bounded by `watch.plan_budget_usd`, a build attempt by its own `--max-budget-usd`.
- Usage limit: when a `claude -p` output shows Claude's usage limit (`auto_run.usage_limit`) or a build exits 75, the
  loop waits for the reset plus a minute, at most `auto_run.LIMIT_POLL_MINUTES` (an unknown reset waits that long), then
  claims again.
- Checkout lock: `.auto/run/watch.lock` (`auto_run.Lock`, holding the process id; a stale one is cleared) so only one
  watcher, and so one build, runs per checkout. A second watcher refuses to start (exit 2).
Presence on the service (`POST /api/v1/runners/beat`, personal token, label = `autotasks.runner_label`): before every
claim the loop beats `watching` (or `paused`), and once a task is claimed it beats `planning #N` / `building #N` with the
task number; each beat carries the day's spend. The reply's `control` is obeyed between steps: `pause` waits one poll
without claiming (beating `paused` each poll) until a person resumes it, `stop` ends the loop cleanly (exit 0, heartbeat
`stopped`). A step that has started always finishes. During the daily-budget pause it beats `paused: daily budget
reached` each poll (so the pages do not show it silent) and still obeys stop. A beat that fails (service unreachable,
refused) is reported once and never stops the loop: the runner then carries on as if nobody had asked it to pause.
Exit 0 = stopped (STOP file or the service's stop), 2 = not started. Stdlib only.
"""
import argparse
import datetime
import importlib.util
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _load(name, file):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


autocfg = _load('autorunner_cfg', 'autocfg.py')
autotasks = _load('autorunner_tasks', 'autotasks.py')
autoplan = _load('autorunner_plan', 'autoplan.py')
autodeliver = autotasks.autodeliver

WATCH_FILE = autoplan.WATCH_FILE
STOP_FILE = Path('.auto') / 'STOP'
LOCK_FILE = Path('.auto') / 'run' / 'watch.lock'
SPEND_DIR = Path('.auto') / 'run'
WAIT_SLICE = 5          # seconds: how often a wait looks for the STOP file
IDLE_BEAT = 30          # seconds: how often the idle wait beats, so a `wake` (or pause, stop) is seen within this long
WAITING_DETAIL = 'waits for an earlier branch to be merged'


def _iso(seconds):
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).isoformat(timespec='seconds')


def _runner():
    return _load('autorunner_run', 'auto_run.py')


def local_day(now):
    """The local date of this computer at epoch `now`, as YYYY-MM-DD."""
    return datetime.datetime.fromtimestamp(now).date().isoformat()


def next_midnight(now):
    """Epoch seconds of the next local midnight after `now`."""
    day = datetime.datetime.fromtimestamp(now).date() + datetime.timedelta(days=1)
    return datetime.datetime.combine(day, datetime.time()).timestamp()


def spend_path(project, now):
    return Path(project) / SPEND_DIR / f'spend-{local_day(now)}.json'


def spent_today(project, now):
    """USD the watcher's `claude -p` calls reported on this local day (0 when the file is missing or unreadable)."""
    try:
        return float(json.loads(spend_path(project, now).read_text(encoding='utf-8'))['spent_usd'])
    except (OSError, ValueError, KeyError, TypeError):
        return 0.0


def add_spend(project, now, cost, task=None, action=None):
    """Add one call's cost to today's spend file -> the day's new total."""
    path = spend_path(project, now)
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        data['spent_usd'] = float(data['spent_usd'])
        if not isinstance(data.get('calls'), list):
            data['calls'] = []
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        data = {'date': local_day(now), 'spent_usd': 0.0, 'calls': []}
    data['spent_usd'] = round(data['spent_usd'] + cost, 6)
    data['calls'].append({'at': _iso(now), 'task': task, 'action': action, 'cost_usd': cost})
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
    return data['spent_usd']


def last_usage(project):
    """The newest Claude usage in `.auto/runs.jsonl` -> (usage, time): `usage` is the line's `plan_usage`
    ({window: {"utilization", "resets_at"}}) and `time` its ISO time; ({}, None) when no line has any (central task #34)."""
    path = Path(project) / '.auto' / 'runs.jsonl'
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return {}, None
    for line in reversed(lines):
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get('plan_usage'), dict) and entry['plan_usage']:
            return entry['plan_usage'], entry.get('time')
    return {}, None


def _when(text):
    try:
        t = datetime.datetime.fromisoformat(str(text).replace('Z', '+00:00'))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.astimezone()


def newest_usage(*pairs):
    """The newest of several (usage, time) pairs whose usage is not empty -> (usage, time), or ({}, None)."""
    found = [(u, t) for u, t in pairs if u and _when(t) is not None]
    return max(found, key=lambda p: _when(p[1])) if found else ({}, None)


def headroom_until(usage, headroom, now):
    """The headroom pause (central task #34): -> the latest reset epoch among the usage windows at or above `headroom`
    percent whose reset is ahead, or None (no headroom set, or no window holds)."""
    if not headroom:
        return None
    held = [w.get('resets_at') for w in (usage or {}).values()
            if isinstance(w, dict) and isinstance(w.get('utilization'), (int, float)) and isinstance(w.get('resets_at'), int)
            and w['utilization'] * 100 >= headroom and w['resets_at'] > now]
    return max(held) if held else None


def _headroom(project):
    try:
        value = autocfg.section(autocfg.load(project), 'usage_limit').get('headroom_percent')
    except (autocfg.ConfigError, OSError):
        return None
    return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 100 else None


def usage_body(project, seen, limited_until, now, cfg=None):
    """The usage fields of a beat (central task #34): the newest usage seen (runs.jsonl or the watcher's own calls),
    when, the usage limit's reset while it holds (else null) and the project's stop threshold."""
    usage, at = newest_usage(last_usage(project), seen or ({}, None))
    try:
        cfg = cfg if cfg is not None else autocfg.load(project)
        stop = autocfg.section(cfg, 'usage_limit').get('stop_at_percent')
    except (autocfg.ConfigError, OSError):
        stop = None
    body = {'limited_until': int(limited_until) if limited_until and limited_until > now else None,
            'stop_at_percent': stop if isinstance(stop, int) and not isinstance(stop, bool) and 1 <= stop <= 100 else 90}
    if usage:
        when = _when(at)
        body.update(usage=usage, usage_at=when.astimezone(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'))
    return body


class Meter:
    """Wraps the `claude(cmd, cwd)` the planner and the runner call: adds each call's cost to the day's spend file and
    remembers a usage limit seen in its output, and the newest Claude usage (`usage`: (plan_usage, ISO time))."""

    def __init__(self, project, clock):
        self.project, self.clock, self.limit, self.usage = project, clock, None, ({}, None)

    def wrap(self, claude, task, action):
        def counted(cmd, cwd, on_line=None):
            code, out = _runner().call_claude(claude, cmd, cwd, on_line)    # live step labels pass through (task #37)
            cost = autoplan.parse_cost(out)
            if cost:
                add_spend(self.project, self.clock(), cost, task, action)
            now = datetime.datetime.fromtimestamp(self.clock()).astimezone()
            seen = _runner().plan_usage(out)
            if seen:
                self.usage = (seen, now.isoformat(timespec='seconds'))
            hit = _runner().usage_limit(out, now=now)
            if hit:
                self.limit = hit
            return code, out
        return counted


def heartbeat(project, state, now, last=None, **extra):
    """Write .auto/run/watch.json: the loop's state, the time and the last step's outcome (and `extra` fields)."""
    path = Path(project) / WATCH_FILE
    data = {'state': state, 'at': _iso(now), 'pid': os.getpid(), **extra}
    if last:
        data['last'] = last
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')


def beat(project, state, task=None, spend=0.0, env=None, send=None, usage=None):
    """POST /api/v1/runners/beat -> the service's control: None (carry on), 'pause' or 'stop'. Raises TaskError (not
    connected, no personal token, refused) or TransportUnavailable; the loop reports those and carries on. `usage` is
    `usage_body(...)`, sent with the beat (central task #34)."""
    t = autotasks.transport(project, env, send)
    body = {'label': autotasks.runner_label(env), 'state': state, 'task': task, 'spend_usd': round(spend, 4)}
    body.update(usage or {})
    reply = autotasks._call(t, 'POST', '/api/v1/runners/beat', body)
    control = reply.get('control')
    return control if control in ('pause', 'stop', 'wake') else None


def _default_build(project, slug, claude, env, send):
    """auto_run.run on the request, with the personal-token transport. The transport is made from auto_run's own copy of
    autodeliver: the runner beats and reports the task only when `isinstance(transport, its HttpTransport)`."""
    auto_run = _load('autorunner_run', 'auto_run.py')
    autotasks.transport(project, env, send)                     # TaskError when central is off or the token is not personal
    cfg = autocfg.load(project)
    token, _ = autotasks.autosafe.central_token(cfg, env)
    transport = auto_run.autodeliver.HttpTransport(cfg['central']['url'], token, send=send,
                                                   project=cfg['central']['project'])
    kw = {'claude': claude} if claude else {}
    return auto_run.run(project, enqueue=slug, transport=transport, **kw)


def _build(project, slug, out, claude, env, send, build, meter):
    """Run the request `slug` and put the result in `out`. A run that exited 0 (no usage limit) but left its request
    pending only waited for an earlier branch to be merged: `ok` and `waiting`."""
    code = (build or _default_build)(project, slug, claude, env, send)
    out.update(ok=code == 0, detail=f'runner exit {code}', exit=code)
    limited = meter is not None and meter.limit
    if code == 0 and not limited and (Path(project) / '.auto' / 'pending' / slug).is_dir():
        out.update(waiting=True, detail=WAITING_DETAIL)     # the run only waited: the request is still pending


def _read_claim(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data.get('number'), data.get('claim')
    except (OSError, ValueError, AttributeError):
        return None, None


def _waiting_request(project):
    """The first pending request, when it is a central task's (`task-<N>-...` with task.json) whose claim is the one
    this computer holds in `.auto/run/tasks/<N>.json` -> (number, folder, claim), else None."""
    pending = _runner().pending_requests(Path(project))
    if not pending:
        return None
    folder = pending[0]
    m = re.match(r'task-(\d+)(?:-|$)', folder.name)
    if not m:
        return None
    number = int(m.group(1))
    in_folder, claim = _read_claim(folder / 'task.json')
    _, held = _read_claim(Path(project) / '.auto' / 'run' / 'tasks' / f'{number}.json')
    if in_folder != number or not isinstance(claim, str) or not claim or claim != held:
        return None
    return number, folder, claim


def setup_problem(project):
    """-> a sentence when this checkout cannot build anything (decision 0012, from task #20), else None: the base branch
    cannot be told, or origin does not have it. Checked before each claim, so no plan is paid for a task that can never
    build. A checkout without an origin remote (local use) has nothing to check."""
    try:
        base = autocfg.detect_base_branch(project)
    except autocfg.BaseBranchUnknown as e:
        return str(e)
    except autocfg.ConfigError as e:
        return f'.claude/auto.json: {e}'
    git = _runner().git
    if not git(project, 'remote', 'get-url', 'origin', check=False):
        return None
    heads = git(project, 'ls-remote', '--heads', 'origin', base, check=False)
    if not heads.strip():
        return f'the base branch "{base}" does not exist on origin (or origin cannot be reached)'
    return None


def _plan_title(folder):
    """The first heading of the request's plan.md, or ''."""
    try:
        lines = (folder / 'plan.md').read_text(encoding='utf-8').splitlines()
    except OSError:
        return ''
    return next((line.lstrip('#').strip() for line in lines if line.startswith('#')), '')


def step(project, claude=None, env=None, send=None, build=None, meter=None, on_start=None, plans_only=False):
    """Claim the next task and plan or build it -> the outcome {'task', 'action', 'ok', 'detail'} (and 'exit' for a
    build), or None when there is nothing to do. Never raises for a failed task: the failure is the outcome. With a
    `meter`, every `claude -p` of the step goes through it (spend and usage limit); `on_start(number, action)` is called
    once the task is claimed, before it is planned or built (the loop beats from it).
    A task request already waiting in `.auto/pending/` (first in line, its claim still the one this computer holds) is
    built again before anything new is claimed; a claim the service says is lost drops the claim file and the folder.
    When that resumed build only waits, the next task is claimed in the same step (`_while_waiting`).
    `plans_only` (the headroom pause, central task #34) claims only a task to plan; a waiting build still resumes."""
    base = claude
    waiting = _waiting_request(project)
    if waiting:
        number, folder, claim = waiting
        if autotasks.check_claim(project, number, claim, env, send) == 'lost':
            (Path(project) / '.auto' / 'run' / 'tasks' / f'{number}.json').unlink(missing_ok=True)
            shutil.rmtree(folder, ignore_errors=True)
        else:
            if on_start:
                on_start(number, 'build')
            out = {'task': number, 'action': 'build', 'title': _plan_title(folder), 'ok': False, 'detail': ''}
            if meter:
                claude = meter.wrap(claude or _runner().run_claude, number, 'build')
            try:
                _build(project, folder.name, out, claude, env, send, build, meter)
            except Exception as e:              # one failed task never ends the loop; the task stays Queued
                out['detail'] = f'{type(e).__name__}: {e}'
            if out.get('waiting'):
                return _while_waiting(project, out, base, env, send, meter, on_start)
            return out
    reply = autotasks.take_next(project, env, send, plans_only=True) if plans_only else autotasks.take_next(project, env, send)
    task = reply.get('task')
    if not task:
        return None
    number, action = task['number'], reply.get('action') or 'plan'
    if on_start:
        on_start(number, action)
    out = {'task': number, 'action': action, 'title': task.get('title', ''), 'ok': False, 'detail': ''}
    if meter:
        base = claude or (autoplan._run_claude if action == 'plan' else _runner().run_claude)
        claude = meter.wrap(base, number, action)
    try:
        if action == 'plan':
            _plan(project, number, out, claude, env, send)
        else:
            slug = autotasks.start(project, number, env, send)
            _build(project, slug, out, claude, env, send, build, meter)
    except Exception as e:                      # one failed task never ends the loop
        out['detail'] = f'{type(e).__name__}: {e}'
        if action != 'plan':
            autotasks.reopen_build(project, number, env, send)      # still Queued: make it takeable again
    return out


def _plan(project, number, out, claude, env, send):
    """Plan task `number` and put the result in `out` (raises what autoplan.plan raises)."""
    r = autoplan.plan(project, number, claude, env, send)
    out.update(ok=r['status'] == 'posted', detail=r['status'] + (f': {r["reason"]}' if r['reason'] else ''))


def _while_waiting(project, waited, claude, env, send, meter, on_start):
    """A resumed build only waited (`waited`): claim the next task so planning goes on meanwhile -> the outcome.
    A `plan` answer is planned as usual; its outcome, when it succeeds, is marked `waiting` (the loop then waits one
    poll), and a failed plan's outcome is returned unchanged. A `build` answer is only started (its own pending folder,
    heartbeat `queued`: no `on_start`, no build) and later steps resume it once it is first in line; if starting it
    fails it is reopened. No task, a build answer, or a claim the service refused or could not answer -> `waited`."""
    try:
        reply = autotasks.take_next(project, env, send)
    except (autotasks.TaskError, autodeliver.TransportUnavailable, autocfg.ConfigError, OSError):
        return waited                           # the resumed build's outcome stands; the next step claims again
    task = reply.get('task')
    if not task:
        return waited
    number, action = task['number'], reply.get('action') or 'plan'
    if action != 'plan':
        try:
            autotasks.start(project, number, env, send)
        except Exception:
            autotasks.reopen_build(project, number, env, send)      # still Queued: make it takeable again
        return waited
    if on_start:
        on_start(number, 'plan')
    out = {'task': number, 'action': 'plan', 'title': task.get('title', ''), 'ok': False, 'detail': ''}
    if meter:
        claude = meter.wrap(claude or autoplan._run_claude, number, 'plan')
    try:
        _plan(project, number, out, claude, env, send)
    except Exception as e:                      # one failed task never ends the loop
        out['detail'] = f'{type(e).__name__}: {e}'
    if out['ok']:
        out['waiting'] = True                   # a request still waits: the loop waits one poll before the next step
    return out


# AUTO_SUPERVISOR_* variables that point a pass at a project, repository, folder or account. A watcher supervises the
# project of its own checkout under its person's sign-in, so it ignores these: set for a standalone supervisor loop, they
# would otherwise make a runner in one project supervise another.
FOREIGN_SUPERVISOR_VARS = ('AUTO_SUPERVISOR_URL', 'AUTO_SUPERVISOR_TOKEN', 'AUTO_SUPERVISOR_PROJECT',
                           'AUTO_SUPERVISOR_PROJECTS', 'AUTO_SUPERVISOR_REPO', 'AUTO_SUPERVISOR_REPO_DIR',
                           'AUTO_SUPERVISOR_BASE')


def supervise_pass(project, env=None):
    """One Supervisor pass for this checkout's project, as `/auto-runner:supervisor` runs it (the Supervise stage under
    this person's own sign-in, decision record 0012) -> (exit code, the lines it printed). The FOREIGN_SUPERVISOR_VARS
    are ignored, so the pass is always for this checkout's project."""
    env = {k: v for k, v in (os.environ if env is None else env).items() if k not in FOREIGN_SUPERVISOR_VARS}
    sup = _load('autorunner_supervisor', 'autosupervisor.py')
    lines = []
    code = sup.main([], env, out=lines.append, settings=sup.resolve_settings(env, repo_dir=str(project)))
    return code, lines


def watch(project, claude=None, env=None, send=None, build=None, clock=time.time, sleep=time.sleep, out=None,
          max_steps=None, check_setup=None, supervise=None):
    """The loop -> 0 when the STOP file ends it. `claude`, `send` and `build(project, slug, claude, env, send) -> exit`
    replace the CLI, the service and the runner in tests; `clock`/`sleep` the time; `max_steps` bounds a test run.
    `supervise(project) -> (exit code, lines)` runs one Supervisor pass every `watch.supervise_minutes` (central task
    T-39); by default `supervise_pass` when the loop runs for real (unbounded, the process environment), none when
    `max_steps` bounds it (`--once`, whose /auto-runner:tick runs its own pass) or a test passes `env`."""
    project = Path(project).resolve()
    stop = project / STOP_FILE
    settings = autocfg.watch(autocfg.load(project))
    poll, daily = float(settings['poll_seconds']), float(settings['daily_budget_usd'])
    every = float(settings.get('supervise_minutes', 15)) * 60
    if supervise is None and max_steps is None and env is None:      # the real watcher (CLI, service): tests inject
        supervise = supervise_pass
    supervise = supervise if every > 0 else None
    runner = _runner()
    lock = runner.Lock(project / LOCK_FILE)
    try:
        lock.acquire()
    except runner.RunnerError:
        print(f'[watch] Not started: another watcher holds {LOCK_FILE} on this checkout (only one build runs per '
              f'checkout). Stop it first (create {STOP_FILE}) or, if none is running, delete that file.',
              file=out or sys.stdout, flush=True)
        return 2
    try:
        return _loop(project, stop, poll, daily, runner, claude, env, send, build, clock, sleep, out, max_steps,
                     check_setup, supervise, every)
    finally:
        lock.release()


def _loop(project, stop, poll, daily, runner, claude, env, send, build, clock, sleep, out, max_steps, check_setup=None,
          supervise=None, every=900.0):
    last, steps, paused, over_budget, beat_problem = None, 0, False, False, None
    reported = False        # beat the service at least once: a clean stop then says so (task #31)
    blocked = None          # a setup problem: no claim until this watcher is restarted (decision 0012, from task #20)
    check_setup = check_setup or setup_problem
    pending = None          # a control the idle wait's beat received; the next turn of the loop obeys it
    seen = ({}, None)       # the newest Claude usage the watcher's own calls saw (central task #34)
    limited_until = None    # epoch of the usage limit's reset while one holds
    headroom_said = False   # the headroom pause was said (once per pause)

    def say(text):
        print(f'[watch] {text}', file=out or sys.stdout, flush=True)

    def report(state, task=None):
        """Beat the service -> its control (None when the beat failed: carry on). A failure is said once."""
        nonlocal beat_problem, reported
        reported = True
        try:
            control = beat(project, state, task, spent_today(project, clock()), env, send,
                           usage_body(project, seen, limited_until, clock()))
        except (autotasks.TaskError, autodeliver.TransportUnavailable, autocfg.ConfigError, OSError) as e:
            if str(e) != beat_problem:
                say(f'could not report to the service ({e}); carrying on')
            beat_problem = str(e)
            return None
        beat_problem = None
        return control

    sup = {'next': clock(), 'off': False, 'said': set()}

    def supervise_now():
        """One Supervisor pass when one is due (central task T-39). Exit 3 (below developer, or refused) ends supervising
        for this run; anything else is said once per distinct message and never stops the watcher."""
        if supervise is None or sup['off'] or clock() < sup['next'] or stop.exists():
            return
        sup['next'] = clock() + every
        try:
            code, lines = supervise(project)
        except Exception as e:                           # noqa: BLE001 - a failed pass never stops the runner
            text = f'supervisor pass failed: {type(e).__name__}: {e}'
            if text not in sup['said']:
                say(text)
            sup['said'].add(text)
            return
        if code == 3:
            say('supervising stopped for this run: ' + (' '.join(lines) or 'the service refused this sign-in'))
            sup['off'] = True
            return
        text = ' / '.join(lines)
        if code == 2:
            if text not in sup['said']:
                say('supervisor not configured: ' + text)
            sup['said'].add(text)
            return
        if text:
            say('supervisor: ' + text)

    def stopped(why):
        heartbeat(project, 'stopped', clock(), last)
        if reported and max_steps is None:
            report('stopped')       # the service then knows this was a clean stop, not a runner gone silent (task #31)
        say(why)
        return 0

    def wait(seconds):
        end = clock() + seconds
        while not stop.exists() and clock() < end:
            sleep(min(WAIT_SLICE, end - clock()))

    say(f'watching {project} (every {poll:g} s when idle; create {STOP_FILE} to stop)')
    while True:
        if stop.exists():
            return stopped('STOP file found: stopping.')
        if max_steps is not None and steps >= max_steps:
            return 0
        supervise_now()
        spent = spent_today(project, clock())
        if spent >= daily:
            if report('paused: daily budget reached') == 'stop':
                return stopped('stopped from the service.')
            until = next_midnight(clock())
            heartbeat(project, 'paused_daily_budget', clock(), last, until=_iso(until), spent_usd=round(spent, 4))
            if not over_budget:
                say(f'daily budget reached ({spent:.2f} of {daily:g} USD today): paused until local midnight')
            over_budget = True
            wait(min(until - clock(), poll))          # beat again each poll so the pages do not show it silent
            continue
        over_budget = False
        room = headroom_until(newest_usage(last_usage(project), seen)[0], _headroom(project), clock())
        idle = ('paused: headroom (resets %s)' % datetime.datetime.fromtimestamp(room).astimezone().strftime('%H:%M')
                if room else 'watching')
        if room and not headroom_said:
            say(f'usage is at the headroom you keep for yourself: taking no new build until {_iso(room)} '
                '(still planning)')
        headroom_said = bool(room)
        control, pending = pending or report('paused' if paused else idle), None
        if control == 'wake':
            say('woken from the service: polling now')
        if control == 'stop':
            return stopped('stopped from the service.')
        if control == 'pause':
            if not paused:
                say('paused from the service: waiting without taking work until someone resumes it')
            paused = True
            heartbeat(project, 'paused', clock(), last)
            wait(poll)
            continue
        if paused:
            say('resumed from the service')
            paused = False
        if blocked is None:
            blocked = check_setup(project)
            if blocked:
                say(f'setup problem: {blocked}. Not taking work until this watcher is restarted after it is fixed.')
        if blocked:
            heartbeat(project, 'setup_error', clock(), last, problem=blocked)
            pending = report('paused: setup problem')
            if max_steps is not None:
                steps += 1
            wait(poll)
            continue
        steps += 1
        meter = Meter(project, clock)
        try:
            result = step(project, claude, env, send, build, meter,
                          on_start=lambda n, a: report(f'{"planning" if a == "plan" else "building"} #{n}', n),
                          plans_only=bool(room))
        except (autotasks.TaskError, autodeliver.TransportUnavailable, autocfg.ConfigError, OSError) as e:
            result = {'task': None, 'action': 'claim', 'ok': False, 'detail': f'could not claim a task: {e}'}
        if result is None:
            heartbeat(project, 'idle', clock(), last)
            end = clock() + poll
            while not stop.exists() and clock() < end and not pending:       # beat now and then: a wake ends the wait
                wait(min(IDLE_BEAT, end - clock()))
                if not stop.exists() and clock() < end:
                    pending = report(idle)
                    supervise_now()
            continue
        seen = newest_usage(seen, meter.usage)
        if result.get('action') == 'plan' and result.get('ok'):
            sup['next'] = clock()                        # a plan was just posted: decide it now, not in 15 minutes
            supervise_now()
        last = {**result, 'at': _iso(clock())}
        what = f'task {result["task"]} ({result["action"]})' if result['task'] else result['action']
        verdict = 'waiting' if result.get('waiting') else 'done' if result['ok'] else 'failed'
        say(f'{what}: {verdict}, {result["detail"]}')
        if result.get('waiting'):
            heartbeat(project, 'waiting_for_merge', clock(), last)
            wait(poll)
        elif meter.limit or result.get('exit') == runner.USAGE_LIMIT_EXIT:
            reset = meter.limit['reset'] if meter.limit else None
            cap = runner.LIMIT_POLL_MINUTES * 60
            pause = min(max(reset.timestamp() - clock() + 60, 0), cap) if reset else cap
            when = _iso(reset.timestamp()) if reset else 'an unknown time'
            limited_until = reset.timestamp() if reset else None
            heartbeat(project, 'waiting_usage_limit', clock(), last, reset=when)
            pending = report('paused: usage limit')          # the pages show the resume time (central task #34)
            say(f'usage limit reached (resets {when}): waiting {pause / 60:.0f} minute(s) before the next claim')
            wait(pause)
        elif not result['ok']:
            heartbeat(project, 'waiting_after_failure', clock(), last)
            wait(poll)


def main(argv=None):
    ap = argparse.ArgumentParser(prog='autowatch.py', description=__doc__.strip().splitlines()[0])
    ap.add_argument('--project', default=os.environ.get('CLAUDE_PROJECT_DIR') or '.')
    ap.add_argument('--once', action='store_true', help='one step (take or continue a task, plan or build it) and return; '
                                                         'for /auto-runner:tick under /loop')
    a = ap.parse_args(argv)
    _load('autorunner_safe', 'autosafe.py').retiring('the watcher (and /auto-runner:start, tick and stop)')
    try:
        return watch(a.project, max_steps=1 if a.once else None)
    except (autocfg.ConfigError, OSError) as e:
        print(f'Not started: {e}')
        return 2


if __name__ == '__main__':
    _load('autorunner_safe', 'autosafe.py').utf8_console()
    sys.exit(main())
