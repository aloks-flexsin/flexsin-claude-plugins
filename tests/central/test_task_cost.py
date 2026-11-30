"""Central service: what a task cost (central task #34, J7). Plan posts and reports carry `facts`; the task keeps them
merged (cost, duration, attempts and 5-hour window points add up), its size from the plan's item count, and its page
shows the cost and how long similar tasks took. Also: a runner's usage beat and a task's progress heartbeat side by side."""
import json

from central import db, runners, tasks

from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, add, api, clock, decide, take, team  # noqa: F401  (fixtures)

ITEM = '- [ ] **E%d Export part %d.** Do it.\n  *Acceptance:* it works.\n'


def items(n):
    return ''.join(ITEM % (i, i) for i in range(1, n + 1))


def plan(app, team, number, claim, n=1, facts=None):
    body = {'claim': claim, 'plan': '## Intent\nExport CSV.', 'items': items(n)}
    if facts is not None:
        body['facts'] = facts
    return api(app, 'POST', '/api/v1/tasks/%d/plan' % number, team['token']['dev'], body)


def report(app, team, number, claim, result='stopped', facts=None):
    body = {'claim': claim, 'result': result}
    if facts is not None:
        body['facts'] = facts
    return api(app, 'POST', '/api/v1/tasks/%d/report' % number, team['token']['dev'], body)


def building(app, team, n_items=1, plan_facts=None):
    n = add(team)
    assert plan(app, team, n, take(app, team)['claim'], n_items, plan_facts).status_code == 200
    assert decide(team, n, 'approve').status_code == 302
    got = take(app, team)
    assert got['action'] == 'build'
    return n, got['claim']


def facts(conn, team, n):
    return tasks.facts_of(tasks.get(conn, team['alpha']['id'], n))


def test_two_reports_add_up_and_other_keys_take_the_newest(app, team, conn):
    n, claim = building(app, team, plan_facts={'cost_usd': 0.3, 'duration_s': 60, 'attempts': 1, 'window_points': None})
    assert report(app, team, n, claim, facts={'cost_usd': 1.2, 'duration_s': 600, 'attempts': 2, 'window_points': 4.5,
                                              'note': 'first'}).status_code == 200
    claim = take(app, team)['claim']                         # stopped: back to approved, taken again
    assert report(app, team, n, claim, 'done', facts={'cost_usd': 0.5, 'duration_s': 300, 'attempts': 1,
                                                      'window_points': 2.0, 'note': 'second'}).status_code == 200
    f = facts(conn, team, n)
    assert f['cost_usd'] == 2.0 and f['duration_s'] == 960 and f['attempts'] == 4 and f['window_points'] == 6.5
    assert f['runs'] == 3 and f['note'] == 'second' and f['size'] == 'S'
    resp = api(app, 'GET', '/api/v1/tasks/%d' % n, team['token']['dev'])
    assert resp.get_json()['task']['facts'] == f


def test_bad_facts_answer_400_and_store_nothing(app, team, conn):
    n, claim = building(app, team)
    before = facts(conn, team, n)
    assert report(app, team, n, claim, facts=['cost']).status_code == 400
    assert report(app, team, n, claim, facts={'blob': 'x' * (64 * 1024)}).status_code == 400
    row = tasks.get(conn, team['alpha']['id'], n)
    assert row['status'] == 'building' and tasks.facts_of(row) == before


def test_plan_sizes_are_s_m_and_l(app, team, conn):
    for count, size in ((2, 'S'), (4, 'M'), (7, 'L')):
        n = add(team, title='Task with %d items' % count)
        assert plan(app, team, n, take(app, team)['claim'], count).status_code == 200
        assert facts(conn, team, n)['size'] == size


def done_task(conn, team, number, size, minutes, points):
    conn.execute("INSERT INTO project_task (id, project_id, number, title, status, facts, created_at, updated_at)"
                 " VALUES (?, ?, ?, ?, 'done', ?, ?, ?)",
                 ('t%d' % number, team['alpha']['id'], number, 'Done %d' % number,
                  json.dumps({'size': size, 'duration_s': minutes * 60, 'window_points': points}),
                  '2026-11-01T00:00:00Z', '2026-11-01T00:00:00Z'))
    conn.commit()


def test_the_similar_line_uses_medians_of_same_size_done_tasks(app, team, conn):
    done_task(conn, team, 101, 'S', 10, 2.0)
    done_task(conn, team, 102, 'S', 30, 6.0)
    done_task(conn, team, 103, 'M', 90, 20.0)                  # another size: not counted
    n, claim = building(app, team, plan_facts={'cost_usd': 0.25, 'duration_s': 120, 'attempts': 1, 'window_points': 1})
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % n).get_data(as_text=True)
    assert 'What it cost: $0.25 · 2 min · 1 points of the 5-hour window · 1 attempt · size S' in page
    assert 'Not enough done tasks of size S yet to compare' in page
    done_task(conn, team, 90, 'S', 20, 5.0)
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % n).get_data(as_text=True)
    assert 'Similar tasks (size S) took ~20 min and ~5% of a 5-hour window' in page


def test_init_db_adds_the_facts_column():
    assert ('project_task', 'facts', 'TEXT') in db.COLUMNS_ADDED


def test_a_runner_usage_beat_and_a_task_progress_heartbeat_live_side_by_side(app, team, conn):
    """The overlap noted on PR #82: task #37's `progress` rides on the task heartbeat, #34's usage on the runner beat."""
    n, claim = building(app, team)
    usage = {'five_hour': {'utilization': 0.5, 'resets_at': int(START.timestamp()) + 3600}}
    resp = api(app, 'POST', '/api/v1/runners/beat', team['token']['dev'],
               {'label': 'r1', 'state': 'building #%d' % n, 'task': n, 'spend_usd': 0.1, 'usage': usage,
                'usage_at': '2026-11-23T08:59:00Z', 'limited_until': None, 'stop_at_percent': 90})
    assert resp.status_code == 200
    progress = {'item': 'E1', 'phase': 'agent', 'step': 'editing app.py'}
    resp = api(app, 'POST', '/api/v1/tasks/%d/heartbeat' % n, team['token']['dev'], {'claim': claim, 'progress': progress})
    assert resp.status_code == 200 and resp.get_json()['task']['progress']['step'] == 'editing app.py'
    assert runners.stored_usage(runners.get(conn, team['alpha']['id'], 'r1')) == usage
    page = team['clients']['dev'].get('/projects/alpha/tasks').get_data(as_text=True)
    assert 'data-usage="ok"' in page


def test_plans_only_skips_tasks_to_build(app, team, conn):
    """J5: a runner keeping headroom asks for a task to plan only."""
    n, claim = building(app, team)
    assert report(app, team, n, claim).status_code == 200                      # stopped: approved again
    assert api(app, 'POST', '/api/v1/tasks/next', team['token']['dev'],
               {'runner': 'r', 'plans_only': True}).get_json()['task'] is None
    m = add(team, title='To plan')
    got = api(app, 'POST', '/api/v1/tasks/next', team['token']['dev'], {'runner': 'r', 'plans_only': True}).get_json()
    assert got['task']['number'] == m and got['action'] == 'plan'
    assert take(app, team)['task']['number'] == n                                # without it: the build comes first
