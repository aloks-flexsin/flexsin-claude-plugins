"""auto-runner plugin: the runner sends what a task cost (central task #34, J4): the report carries cost, duration,
attempts and 5-hour window points summed from this run's `.auto/runs.jsonl` lines; a watcher plan sends the same with
its plan post. Fake central (FakeTasks), scratch git repos, fake agents."""
import json

import pytest

from tests.auto_runner.fake_central import FakeTasks
from tests.auto_runner.test_autowatch import FakeClaude
from tests.auto_runner.test_resume_request import ENV, ITEMS, aw, sender
from tests.auto_runner.test_runner import ar, picking_agent, project, write_queue  # noqa: F401  (project is a fixture)

RESET = 1_800_003_600


def usage_line(u):
    return json.dumps({'type': 'rate_limit_event', 'rate_limit_info': {'unifiedWindows': {
        'five_hour': {'utilization': u, 'resetsAt': RESET}}}})


def test_cost_facts_sum_the_lines_and_measure_the_window():
    lines = [{'cost_usd': 0.5, 'duration_s': 60, 'plan_usage': {'five_hour': {'utilization': 0.40, 'resets_at': RESET}}},
             {'cost_usd': None, 'duration_s': 30.5},
             {'cost_usd': 0.25, 'duration_s': 10, 'plan_usage': {'five_hour': {'utilization': 0.47, 'resets_at': RESET}}}]
    assert ar.autotasks.cost_facts(lines) == {'cost_usd': 0.75, 'duration_s': 100.5, 'attempts': 3, 'window_points': 7.0}
    before = {'plan_usage': {'five_hour': {'utilization': 0.35, 'resets_at': RESET}}}
    assert ar.autotasks.cost_facts(lines, baseline=before)['window_points'] == 12.0       # the same window: from before
    other = {'plan_usage': {'five_hour': {'utilization': 0.1, 'resets_at': RESET - 18000}}}
    assert ar.autotasks.cost_facts(lines, baseline=other)['window_points'] == 7.0         # an older window: ignored
    down = [lines[2], lines[0]]
    assert ar.autotasks.cost_facts(down)['window_points'] == 0.0                          # a reset between: floored at 0
    assert ar.autotasks.cost_facts([{'cost_usd': 0.1, 'duration_s': 5}])['window_points'] is None


def central_project(project, monkeypatch):
    cfg_path = project / '.claude' / 'auto.json'
    cfg = json.loads(cfg_path.read_text(encoding='utf-8'))
    cfg['central'] = {'enabled': True, 'url': 'https://central.example', 'project': 'acme-web'}
    cfg_path.write_text(json.dumps(cfg), encoding='utf-8')
    ar.git(project, 'commit', '-q', '-am', 'central')
    write_queue(project, '# Queue\n\n## Needs a person\n- nothing\n')
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)


def test_a_run_reports_its_cost_facts(project, monkeypatch):
    central_project(project, monkeypatch)
    (project / '.auto' / 'runs.jsonl').write_text(json.dumps(
        {'time': 'x', 'cost_usd': 9.0, 'duration_s': 999, 'plan_usage': {'five_hour': {'utilization': 0.30, 'resets_at': RESET}}})
        + '\n', encoding='utf-8')                                     # an earlier run: not counted, but its baseline
    svc = FakeTasks()
    svc.add(7, 'Two parts').update(status='approved', plan='## Intent\nTwo parts.\n', items=ITEMS)
    inner, used = picking_agent(), [0.36, 0.42]

    def agent(cmd, cwd):
        code, _ = inner(cmd, cwd)
        u = used.pop(0)
        return code, usage_line(u) + '\n' + json.dumps({'type': 'result', 'result': 'done', 'total_cost_usd': 0.4})
    out = aw.step(project, agent, ENV, sender(svc))
    assert out['ok'] is True
    facts = svc.reports[-1]['facts']
    assert facts['cost_usd'] == pytest.approx(0.8) and facts['attempts'] == 2
    assert facts['window_points'] == pytest.approx(12.0)              # 42% now, 30% before the run (same window)
    assert isinstance(facts['duration_s'], float) and facts['duration_s'] >= 0


def test_without_usage_lines_window_points_is_null(project, monkeypatch):
    central_project(project, monkeypatch)
    svc = FakeTasks()
    svc.add(7, 'Two parts').update(status='approved', plan='## Intent\nTwo parts.\n', items=ITEMS)
    assert aw.step(project, picking_agent(), ENV, sender(svc))['ok'] is True
    facts = svc.reports[-1]['facts']
    assert facts['window_points'] is None and facts['attempts'] == 2 and facts['cost_usd'] == 0


def test_a_watcher_plan_sends_its_cost_with_the_plan(project, monkeypatch):
    central_project(project, monkeypatch)
    svc = FakeTasks()
    svc.add(8, 'CSV export', 'Export the table as CSV.')
    base = FakeClaude()

    def claude(cmd, cwd):
        code, out = base(cmd, cwd)
        return code, usage_line(0.5 if base.roles[-1] == 'plan' else 0.53) + '\n' + out
    out = aw.step(project, claude, ENV, sender(svc))
    assert out['action'] == 'plan' and out['ok'] is True
    facts = svc.posted[-1]['facts']
    assert facts['cost_usd'] == pytest.approx(0.15) and facts['attempts'] == 1
    assert facts['window_points'] == pytest.approx(3.0) and facts['duration_s'] >= 0


def test_the_report_also_carries_the_task_facts(project, monkeypatch):
    """Central task #35, Y3: the summary facts ride on the same report as the cost."""
    central_project(project, monkeypatch)
    svc = FakeTasks()
    svc.add(7, 'Two parts').update(status='approved', plan='## Intent\nTwo parts.\n', items=ITEMS)
    assert aw.step(project, picking_agent(), ENV, sender(svc))['ok'] is True
    facts = svc.reports[-1]['facts']
    assert {'items', 'commits', 'files', 'follow_ups', 'set_aside', 'release', 'cost_usd'} <= set(facts)
    assert [i['id'] for i in facts['items']] == ['R1', 'R2'] and all(i['state'] == 'done' for i in facts['items'])
