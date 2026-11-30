"""Central service: live progress of a task being built (central task #37). The runner sends its latest step with the
task heartbeat; only the latest is kept; the task page shows it and re-fetches just that part while the task is built."""
import datetime
import json

from central import tasks

from .test_my_work import building_task, send_run
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, api, clock, team  # noqa: F401  (fixtures)


def heartbeat(app, team, n, claim, who='dev', **body):
    return api(app, 'POST', '/api/v1/tasks/%d/heartbeat' % n, team['token'][who], dict(body, claim=claim))


def step(phase='agent', item='E1', text='editing central/tasks.py', at='2026-11-23T09:05:00Z'):
    return {'phase': phase, 'item': item, 'step': text, 'step_at': at}


def stored(conn, team, n):
    return conn.query_one('SELECT progress, progress_at FROM project_task WHERE project_id = ? AND number = ?',
                          (team['alpha']['id'], n))


def test_the_latest_step_is_stored_and_replaces_the_one_before(app, team, conn, clock):
    n, claim = building_task(app, team)
    resp = heartbeat(app, team, n, claim, state='building', progress=step())
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert resp.get_json()['task']['progress']['step'] == 'editing central/tasks.py'
    clock.now = START + datetime.timedelta(minutes=1)
    heartbeat(app, team, n, claim, progress=step('tests', text='independent test run'))
    row = stored(conn, team, n)
    assert json.loads(row['progress']) == {'item': 'E1', 'phase': 'tests', 'step': 'independent test run',
                                           'step_at': '2026-11-23T09:05:00Z'}
    assert row['progress_at'] == '2026-11-23T09:01:00Z'
    heartbeat(app, team, n, claim, progress=step('checks', at='2026-11-23T14:35:00+05:30'))
    assert json.loads(stored(conn, team, n)['progress'])['step_at'] == '2026-11-23T09:05:00Z'   # stored in one format
    heartbeat(app, team, n, claim)                                   # a heartbeat without progress keeps the last one
    assert json.loads(stored(conn, team, n)['progress'])['phase'] == 'checks'


def test_bad_progress_is_refused_and_nothing_changes(app, team, conn, clock):
    n, claim = building_task(app, team)
    for bad in ('x', step(phase='coding'), step(item='E 1; rm'), dict(step(), step=7), step(at='yesterday')):
        resp = heartbeat(app, team, n, claim, progress=bad)
        assert resp.status_code == 400, bad
    assert stored(conn, team, n)['progress'] is None


def test_a_step_is_capped_cleaned_and_redacted(app, team, conn, clock):
    n, claim = building_task(app, team)
    text = 'running curl\x1b[31m with ghp_' + 'a' * 36 + '\n' + 'x' * 300
    heartbeat(app, team, n, claim, progress=step(text=text))
    saved = json.loads(stored(conn, team, n)['progress'])['step']
    assert len(saved) <= tasks.MAX_STEP and '\x1b' not in saved and '\n' not in saved
    assert 'ghp_' + 'a' * 36 not in saved


def test_only_the_claims_runner_sends_progress(app, team, conn, clock):
    n, claim = building_task(app, team)
    assert heartbeat(app, team, n, 'not-the-claim', progress=step()).status_code == 409
    assert stored(conn, team, n)['progress'] is None


def test_the_page_shows_the_live_step_and_polls_only_while_building(app, team, conn, clock):
    n, claim = building_task(app, team)
    clock.now = datetime.datetime(2026, 11, 23, 9, 10, tzinfo=datetime.timezone.utc)
    send_run(app, team, n)
    heartbeat(app, team, n, claim, progress=step(item='E2', text='editing central/runs.py'))
    page = team['clients']['viewer'].get('/projects/alpha/tasks/%d' % n).get_data(as_text=True)
    assert 'id="task-live" data-live-url="/projects/alpha/tasks/%d/progress" data-live-every="8"' % n in page
    assert 'data-refresh="120"' in page                              # the bar updates in place; the rest every 2 min
    assert 'aria-current="step">Agent working</li>' in page and '<code>E2</code> <strong>editing central/runs.py</strong>' in page
    assert '1 of 2 items' in page and 'on E2' in page

    frag = team['clients']['viewer'].get('/projects/alpha/tasks/%d/progress' % n)
    assert frag.status_code == 200 and frag.headers['X-Live'] == 'on' and frag.headers['Cache-Control'] == 'no-store'
    html = frag.get_data(as_text=True)
    assert '<html' not in html and 'editing central/runs.py' in html and 'class="phase-steps"' in html

    heartbeat(app, team, n, claim, progress=step('push', item='E2', text='pushing the branch'))
    html = team['clients']['viewer'].get('/projects/alpha/tasks/%d/progress' % n).get_data(as_text=True)
    assert 'aria-current="step">Push</li>' in html and html.count('<li class="done">') == 4   # starting..checks done


def test_polling_stops_once_the_task_is_done(app, team, conn, clock):
    n, claim = building_task(app, team)
    heartbeat(app, team, n, claim, progress=step())
    clock.now = datetime.datetime(2026, 11, 23, 9, 10, tzinfo=datetime.timezone.utc)
    send_run(app, team, n, finished=True)
    api(app, 'POST', '/api/v1/tasks/%d/report' % n, team['token']['dev'], {'claim': claim, 'result': 'done'})
    frag = team['clients']['viewer'].get('/projects/alpha/tasks/%d/progress' % n)
    assert frag.headers['X-Live'] == 'off' and 'class="phase-steps"' not in frag.get_data(as_text=True)
    page = team['clients']['viewer'].get('/projects/alpha/tasks/%d' % n).get_data(as_text=True)
    assert 'data-live-every' not in page


def test_strangers_and_unknown_tasks_get_404(app, team, conn, world):
    from .test_access import signed_in
    from central import accounts
    accounts.create(conn, 'nobody@example.com', 'violet-anchor-58-tide')
    stranger = signed_in(app, 'nobody@example.com')
    n, _ = building_task(app, team)
    assert stranger.get('/projects/alpha/tasks/%d/progress' % n).status_code == 404
    assert team['clients']['viewer'].get('/projects/alpha/tasks/999/progress').status_code == 404
