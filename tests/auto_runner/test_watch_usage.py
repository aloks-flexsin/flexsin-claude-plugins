"""auto-runner plugin: the watcher sends Claude's usage with each beat (central task #34, J1): the newest `plan_usage`
in `.auto/runs.jsonl` and when it was seen, the usage limit's reset while it holds, and the stop threshold."""
import json

import pytest

from tests.auto_runner.test_autowatch import (Clock, aw, presence, watch_via, watched)  # noqa: F401  (fixtures)
from tests.auto_runner.test_central_tasks import add_task, env, team  # noqa: F401  (fixtures)
from tests.auto_runner.test_init_central import central  # noqa: F401  (fixture)
from tests.auto_runner.test_runner import project  # noqa: F401  (fixture)

U1 = {'five_hour': {'utilization': 0.4, 'resets_at': 1_800_003_600}}
U2 = {'five_hour': {'utilization': 0.72, 'resets_at': 1_800_003_600},
      'seven_day': {'utilization': 0.41, 'resets_at': 1_800_300_000}}


def runs(p, *entries):
    path = p / '.auto' / 'runs.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(e) + '\n' for e in entries), encoding='utf-8')


def test_last_usage_is_the_newest_line_with_usage(tmp_path):
    assert aw.last_usage(tmp_path) == ({}, None)
    runs(tmp_path, {'time': '2026-11-30T09:00:00+05:30', 'plan_usage': U1},
         {'time': '2026-11-30T10:00:00+05:30', 'plan_usage': U2},
         {'time': '2026-11-30T11:00:00+05:30', 'plan_usage': {}})
    (tmp_path / '.auto' / 'runs.jsonl').open('a', encoding='utf-8').write('not json\n')
    assert aw.last_usage(tmp_path) == (U2, '2026-11-30T10:00:00+05:30')


def test_usage_body_picks_the_newest_and_drops_a_passed_limit(tmp_path):
    runs(tmp_path, {'time': '2026-11-30T10:00:00+00:00', 'plan_usage': U1})
    body = aw.usage_body(tmp_path, (U2, '2026-11-30T11:00:00+00:00'), 2_000, 1_000, cfg={})
    assert body == {'usage': U2, 'usage_at': '2026-11-30T11:00:00Z', 'limited_until': 2_000, 'stop_at_percent': 90}
    body = aw.usage_body(tmp_path, (U2, '2026-11-30T09:00:00+00:00'), 2_000, 3_000,
                         cfg={'usage_limit': {'stop_at_percent': 75}})
    assert body['usage'] == U1 and body['limited_until'] is None and body['stop_at_percent'] == 75
    assert aw.usage_body(tmp_path / 'none', ({}, None), None, 0, cfg={}) == {'limited_until': None, 'stop_at_percent': 90}


def test_each_beat_carries_the_usage_from_runs_jsonl(watched, central, team, env):
    runs(watched, {'time': '2026-11-30T10:00:00+00:00', 'plan_usage': U2, 'cost_usd': 0.1})
    runners, clock = presence(central), Clock()
    assert watch_via(watched, runners, env, clock, max_steps=1) == 0         # nothing to do: idles
    assert runners.beats and all(b['usage'] == U2 and b['usage_at'] == '2026-11-30T10:00:00Z' for b in runners.beats)
    assert all(b['limited_until'] is None and b['stop_at_percent'] == 90 for b in runners.beats)


def test_limited_until_is_sent_while_the_limit_holds_then_null(watched, central, team, env):
    add_task(central, team)
    clock = Clock()
    reset = int(clock.now) + 600
    calls = []

    def limited(cmd, cwd):
        calls.append(1)
        if len(calls) == 1:
            return 1, json.dumps({'type': 'result', 'is_error': True, 'total_cost_usd': 0.02,
                                  'result': f'Claude AI usage limit reached|{reset}'})
        return 0, json.dumps({'type': 'result', 'result': 'nothing', 'total_cost_usd': 0.0})

    runners = presence(central)
    assert watch_via(watched, runners, env, clock, limited, max_steps=2) == 0
    states = runners.states()
    i = states.index('paused: usage limit')
    assert runners.beats[i]['limited_until'] == reset                  # sent as the wait starts
    assert runners.beats[i + 1]['state'] == 'watching' and runners.beats[i + 1]['limited_until'] is None   # passed


def test_usage_from_the_watchers_own_calls_is_sent(watched, central, team, env):
    add_task(central, team)
    stream = json.dumps({'type': 'rate_limit_event', 'rate_limit_info': {'unifiedWindows': {
        'five_hour': {'utilization': 0.55, 'resetsAt': 1_800_009_000}}}})
    from tests.auto_runner.test_autowatch import FakeClaude
    base = FakeClaude()

    def claude(cmd, cwd):
        code, out = base(cmd, cwd)
        return code, stream + '\n' + out
    runners, clock = presence(central), Clock()
    assert watch_via(watched, runners, env, clock, claude, max_steps=2) == 0      # plans the task, then idles
    after = [b for b in runners.beats if b.get('usage')]
    assert after and after[-1]['usage'] == {'five_hour': {'utilization': 0.55, 'resets_at': 1_800_009_000}}
    assert after[-1]['usage_at'].endswith('Z')


# ---------- J5: optional headroom keeps room for the person's own use ----------

from tests.auto_runner.test_autowatch import ITEMS, PLAN, approve, server_task  # noqa: E402
from tests.auto_runner.test_central_tasks import add_task as _add  # noqa: E402,F811


def headroom(p, value):
    path = p / '.claude' / 'auto.json'
    cfg = json.loads(path.read_text(encoding='utf-8'))
    cfg['usage_limit'] = {'headroom_percent': value} if value else {}
    path.write_text(json.dumps(cfg), encoding='utf-8')


def approved_task(watched, central, team, env):
    n = _add(central, team)['number']
    aw.autotasks.take_next(watched, env, central.send)
    aw.autotasks.post_plan(watched, n, PLAN, ITEMS, env, central.send)
    approve(central, team, n)
    return n


def busy(p, utilization, resets_at):
    runs(p, {'time': '2026-11-30T10:00:00+00:00', 'plan_usage': {'five_hour': {'utilization': utilization,
                                                                               'resets_at': resets_at}}})


def test_headroom_unset_does_not_stop_a_claim(watched, central, team, env):
    n = approved_task(watched, central, team, env)
    busy(watched, 0.7, 1_800_003_600)
    runners, clock = presence(central), Clock()
    builds = []
    assert watch_via(watched, runners, env, clock, build=lambda *a: builds.append(a) or 0, max_steps=1) == 0
    assert builds and f'building #{n}' in runners.states()


def test_headroom_reached_claims_no_build_and_beats_the_pause(watched, central, team, env, capsys):
    n = approved_task(watched, central, team, env)
    headroom(watched, 60)
    busy(watched, 0.7, 1_800_003_600)
    runners, clock = presence(central), Clock()
    builds = []
    assert watch_via(watched, runners, env, clock, build=lambda *a: builds.append(a) or 0, max_steps=1) == 0
    assert builds == [] and server_task(central, n)['status'] == 'approved'
    import datetime
    hhmm = datetime.datetime.fromtimestamp(1_800_003_600).astimezone().strftime('%H:%M')
    assert runners.states()[0] == f'paused: headroom (resets {hhmm})'
    assert set(runners.states()) == {f'paused: headroom (resets {hhmm})'}           # the idle wait too
    assert 'headroom you keep for yourself' in capsys.readouterr().out


def test_a_passed_reset_lets_it_claim(watched, central, team, env):
    n = approved_task(watched, central, team, env)
    headroom(watched, 60)
    busy(watched, 0.7, 1_799_999_000)                    # the window already reset
    runners, clock = presence(central), Clock()
    builds = []
    assert watch_via(watched, runners, env, clock, build=lambda *a: builds.append(a) or 0, max_steps=1) == 0
    assert builds and f'building #{n}' in runners.states()


def test_a_task_to_plan_is_still_planned_under_headroom(watched, central, team, env):
    n = _add(central, team)['number']
    headroom(watched, 60)
    busy(watched, 0.7, 1_800_003_600)
    runners, clock = presence(central), Clock()
    assert watch_via(watched, runners, env, clock, max_steps=1) == 0
    assert f'planning #{n}' in runners.states() and server_task(central, n)['status'] == 'plan_review'


def test_headroom_until_picks_the_latest_holding_window():
    usage = {'five_hour': {'utilization': 0.65, 'resets_at': 200}, 'seven_day': {'utilization': 0.61, 'resets_at': 900},
             'other': {'utilization': 0.2, 'resets_at': 5000}}
    assert aw.headroom_until(usage, 60, 100) == 900
    assert aw.headroom_until(usage, 62, 100) == 200
    assert aw.headroom_until(usage, 60, 1000) is None and aw.headroom_until(usage, None, 100) is None


# ---------- T-39 O2: the watcher supervises its project too ----------

class FakeSupervisor:
    def __init__(self, code=0, lines=('merged 1 pull request',), raises=None):
        self.code, self.lines, self.raises, self.at = code, list(lines), raises, []

    def __call__(self, project, clock):
        self.at.append(clock.now)
        if self.raises:
            raise self.raises
        return self.code, self.lines


def watch_sup(watched, central, env, clock, sup, **kw):
    return aw.watch(watched, None, env, central.send, clock=clock.time, sleep=clock.sleep,
                    supervise=lambda p: sup(p, clock), **kw)


def test_a_pass_runs_at_once_and_then_every_15_minutes(watched, central, env, capsys):
    clock, sup = Clock(), FakeSupervisor()
    start = clock.now
    assert watch_sup(watched, central, env, clock, sup, max_steps=4) == 0      # four idle polls of 60 s... and more
    assert sup.at[0] == start and all(b - a >= 900 for a, b in zip(sup.at, sup.at[1:]))
    assert 'supervisor: merged 1 pull request' in capsys.readouterr().out


def test_fifteen_minutes_of_idling_runs_two_passes(watched, central, env):
    clock, sup = Clock(), FakeSupervisor()
    stop = watched / '.auto' / 'STOP'

    def on_sleep():
        if clock.now >= 1_800_000_000 + 16 * 60:
            stop.write_text('', encoding='utf-8')
    clock.on_sleep = on_sleep
    assert watch_sup(watched, central, env, clock, sup) == 0
    assert len(sup.at) == 2 and sup.at[1] - sup.at[0] >= 900


def test_zero_minutes_runs_none(watched, central, env):
    path = watched / '.claude' / 'auto.json'
    cfg = json.loads(path.read_text(encoding='utf-8'))
    cfg['watch']['supervise_minutes'] = 0
    path.write_text(json.dumps(cfg), encoding='utf-8')
    clock, sup = Clock(), FakeSupervisor()
    assert watch_sup(watched, central, env, clock, sup, max_steps=2) == 0
    assert sup.at == []


def test_below_developer_is_said_once_and_supervising_stops(watched, central, env, capsys):
    clock, sup = Clock(), FakeSupervisor(code=3, lines=['you are below developer in this project'])
    stop = watched / '.auto' / 'STOP'
    clock.on_sleep = lambda: clock.now >= 1_800_000_000 + 40 * 60 and stop.write_text('', encoding='utf-8')
    assert watch_sup(watched, central, env, clock, sup) == 0
    out = capsys.readouterr().out
    assert len(sup.at) == 1 and out.count('supervising stopped for this run') == 1


def test_a_raising_pass_is_said_once_and_the_runner_carries_on(watched, central, team, env, capsys):
    from tests.auto_runner.test_central_tasks import add_task as _add2
    n = _add2(central, team)['number']
    clock, sup = Clock(), FakeSupervisor(raises=RuntimeError('github is down'))
    runners = presence(central)
    from tests.auto_runner.test_autowatch import FakeClaude
    assert aw.watch(watched, FakeClaude(), env, runners.send, clock=clock.time, sleep=clock.sleep,
                    supervise=lambda p: sup(p, clock), max_steps=3) == 0
    out = capsys.readouterr().out
    assert out.count('supervisor pass failed: RuntimeError: github is down') == 1
    assert f'planning #{n}' in runners.states()                                  # the claim still happened


def test_once_bounded_or_injected_runs_never_supervise_by_default(watched, central, env, monkeypatch):
    called = []
    monkeypatch.setattr(aw, 'supervise_pass', lambda *a, **k: called.append(a) or (0, []))
    clock = Clock()
    assert aw.watch(watched, None, env, central.send, clock=clock.time, sleep=clock.sleep, max_steps=1) == 0
    (watched / '.auto' / 'STOP').write_text('', encoding='utf-8')
    assert aw.watch(watched, None, env, central.send, clock=clock.time, sleep=clock.sleep) == 0
    assert called == []


def test_the_real_watcher_supervises_by_default(watched, monkeypatch):
    called = []
    monkeypatch.setattr(aw, 'supervise_pass', lambda project, env=None: called.append(project) or (0, []))
    (watched / '.auto' / 'STOP').write_text('', encoding='utf-8')
    seen = {}
    real_loop = aw._loop

    def loop(*args):
        seen['supervise'] = args[14]
        return 0
    monkeypatch.setattr(aw, '_loop', loop)
    assert aw.watch(watched) == 0 and seen['supervise'] is aw.supervise_pass
    monkeypatch.setattr(aw, '_loop', real_loop)


def test_supervise_pass_runs_the_supervisor_for_this_checkout(tmp_path, monkeypatch):
    sup = aw._load('autorunner_supervisor', 'autosupervisor.py')
    seen = {}

    def fake_main(argv, env, out=print, settings=None):
        seen['argv'], seen['settings'] = argv, settings
        out('Supervisor: nothing to do')
        return 0
    monkeypatch.setattr(sup, 'main', fake_main)
    monkeypatch.setattr(sup, 'resolve_settings', lambda env, repo_dir=None: ({'repo_dir': repo_dir}, []))
    assert aw.supervise_pass(tmp_path, {}) == (0, ['Supervisor: nothing to do'])
    assert seen['argv'] == [] and seen['settings'][0]['repo_dir'] == str(tmp_path)


def test_a_posted_plan_is_supervised_at_once(watched, central, team, env):
    """0.29.1: right after the watcher posts a plan it runs a Supervisor pass, so the plan is decided without waiting."""
    from tests.auto_runner.test_central_tasks import add_task as _add3
    from tests.auto_runner.test_autowatch import FakeClaude
    _add3(central, team)
    clock, sup = Clock(), FakeSupervisor()
    runners = presence(central)
    assert aw.watch(watched, FakeClaude(), env, runners.send, clock=clock.time, sleep=clock.sleep,
                    supervise=lambda p: sup(p, clock), max_steps=1) == 0
    assert len(sup.at) == 2                                   # one at the start, one as soon as the plan was posted
    assert sup.at[1] - sup.at[0] < 900


def test_supervise_pass_ignores_variables_that_point_at_another_project(tmp_path, monkeypatch):
    sup = aw._load('autorunner_supervisor', 'autosupervisor.py')
    seen = {}

    def fake_resolve(env, repo_dir=None):
        seen['env'] = dict(env)
        return {'repo_dir': repo_dir}, []
    monkeypatch.setattr(sup, 'resolve_settings', fake_resolve)
    monkeypatch.setattr(sup, 'main', lambda argv, env, out=print, settings=None: seen.update(main_env=dict(env)) or 0)
    env = {'AUTO_SUPERVISOR_PROJECT': 'erp', 'AUTO_SUPERVISOR_PROJECTS': 'erp=C:/erp', 'AUTO_SUPERVISOR_REPO': 'o/erp',
           'AUTO_SUPERVISOR_REPO_DIR': 'C:/erp', 'AUTO_SUPERVISOR_URL': 'https://x', 'AUTO_SUPERVISOR_TOKEN': 'arp_other',
           'AUTO_SUPERVISOR_BASE': 'origin/dev', 'AUTO_SUPERVISOR_GITHUB_TOKEN': 'gh', 'PATH': '/bin'}
    aw.supervise_pass(tmp_path, env)
    for found in (seen['env'], seen['main_env']):
        assert not any(k in found for k in aw.FOREIGN_SUPERVISOR_VARS)
        assert found['AUTO_SUPERVISOR_GITHUB_TOKEN'] == 'gh' and found['PATH'] == '/bin'
