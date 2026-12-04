"""Central service: the timesheet (timesheet.py) and the person time it reads (persontime.py): the hours and tokens of
each delivered task, the internal and client CSV, the printable client copy and the owner's tokens switch."""
import csv
import datetime
import io
import json

from central import audit, mcp_runner, persontime, tasks, timesheet

from .test_access import post
from .test_mcp import ok, refused, token
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_summary import FACTS, done_task
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

TOKENS = {'input_tokens': 1200, 'output_tokens': 3400, 'cache_read_tokens': 50000, 'cache_write_tokens': 8000}
RANGE = {'from': '2026-11-01', 'to': '2026-11-30'}


def delivered(conn, team, title='CSV export', **extra):
    return done_task(conn, team, facts=dict(FACTS, duration_s=5400, cost_usd=1.25, **extra), title=title)


def under_review(conn, team, title='Plan me'):
    row = tasks.create(conn, team['alpha'], team['accounts']['admin'], team['accounts']['dev'], title, '', START)
    conn.execute("UPDATE project_task SET status = 'plan_review', plan = 'p', items = 'i' WHERE id = ?", (row['id'],))
    conn.commit()
    return row['number']


def query(**args):
    return '&'.join('%s=%s' % kv for kv in dict(RANGE, **args).items())


def test_a_delivered_task_has_its_claude_hours_tokens_and_cost(conn, team):
    row = delivered(conn, team, **TOKENS)
    s = timesheet.sheet(conn, team['alpha'], datetime.date(2026, 11, 1), datetime.date(2026, 11, 30))
    [r] = s['rows']
    assert (r['number'], r['date'], r['claude_s'], r['person_s'], r['cost_usd']) == (row['number'], '2026-11-23', 5400, 0, 1.25)
    assert r['tokens'] == dict(TOKENS, total=62600)
    assert s['totals']['tokens'] == 62600 and timesheet.hours(s['totals']['total_s']) == '1.50'
    assert timesheet.sheet(conn, team['alpha'], datetime.date(2026, 12, 1), datetime.date(2026, 12, 31))['rows'] == []


def test_tokens_are_not_recorded_when_no_run_sent_them(app, conn, team):
    delivered(conn, team)
    page = team['clients']['manager'].get('/projects/alpha/timesheet?' + query()).get_data(as_text=True)
    assert 'data-task=' in page and 'not recorded' in page and '0 of 1 tasks recorded' in page


def test_tokens_add_up_across_reports(conn, team):
    merged = tasks.merge_facts(tasks.merge_facts({}, dict(TOKENS, duration_s=60)), dict(TOKENS, duration_s=30))
    assert merged['input_tokens'] == 2400 and merged['cache_read_tokens'] == 100000 and merged['duration_s'] == 90


def test_person_time_runs_from_opening_the_plan_to_deciding_it(app, conn, team, clock):
    n = under_review(conn, team)
    assert team['clients']['viewer'].get('/projects/alpha/tasks/%d' % n).status_code == 200      # cannot decide
    assert team['clients']['owner'].get('/projects/alpha/tasks/%d' % n).status_code == 200
    assert team['clients']['manager'].get('/projects/alpha/tasks/%d' % n).status_code == 200
    clock.now = START + datetime.timedelta(minutes=12)
    assert team['clients']['manager'].get('/projects/alpha/tasks/%d' % n).status_code == 200      # keeps the first time
    clock.now = START + datetime.timedelta(minutes=15)
    assert post(team['clients']['manager'], '/projects/alpha/tasks/%d/decide' % n, decision='approve').status_code == 302
    rows = {r['account_id']: r for r in conn.query('SELECT * FROM person_time')}
    assert set(rows) == {team['accounts']['manager']['id'], team['accounts']['owner']['id']}
    mine = rows[team['accounts']['manager']['id']]
    assert (mine['seconds'], mine['action'], mine['task_number'], mine['kind']) == (900, 'plan.approve', n, 'plan')
    other = rows[team['accounts']['owner']['id']]
    assert other['done_at'] and other['seconds'] is None                 # someone else decided: not counted


def test_person_time_is_capped(conn, team):
    alpha, manager = team['alpha'], team['accounts']['manager']
    persontime.opened(conn, alpha, manager, 'plan', 'task:1', 1, START)
    assert persontime.decided(conn, alpha, manager, 'task:1', 'plan.approve',
                              START + datetime.timedelta(hours=5)) == int(persontime.CAP.total_seconds())


def test_person_time_counts_on_its_task_and_other_time_is_listed(conn, team):
    row = delivered(conn, team)
    alpha, manager = team['alpha'], team['accounts']['manager']
    at = datetime.datetime(2026, 11, 20, 10, 0, tzinfo=datetime.timezone.utc)
    persontime.opened(conn, alpha, manager, 'blocker', persontime.blocker_ref('T%d-ab12' % row['number']),
                      persontime.blocker_task('T%d-ab12' % row['number']), at)
    persontime.decided(conn, alpha, manager, persontime.blocker_ref('T%d-ab12' % row['number']), 'blocker.answer',
                       at + datetime.timedelta(minutes=30))
    persontime.opened(conn, alpha, manager, 'blocker', 'blocker:B1', persontime.blocker_task('B1'), at)
    persontime.decided(conn, alpha, manager, 'blocker:B1', 'blocker.answer', at + datetime.timedelta(minutes=6))
    open_task = under_review(conn, team, 'Still open')                    # its time waits for its delivery
    persontime.opened(conn, alpha, manager, 'plan', persontime.task_ref(open_task), open_task, at)
    persontime.decided(conn, alpha, manager, persontime.task_ref(open_task), 'plan.approve', at + datetime.timedelta(minutes=9))
    conn.commit()
    s = timesheet.sheet(conn, alpha, datetime.date(2026, 11, 1), datetime.date(2026, 11, 30))
    assert s['rows'][0]['person_s'] == 1800
    assert [(o['number'], o['seconds']) for o in s['other']] == [(None, 360)]
    assert s['totals']['total_s'] == 5400 + 1800 + 360


def test_blocker_task_numbers():
    assert persontime.blocker_task('T12-ab12cd34') == 12
    assert persontime.blocker_task('B1') is None
    assert persontime.blocker_task('B1', 7) == 7


def test_the_internal_csv_has_every_token_column(app, conn, team):
    delivered(conn, team, **TOKENS)
    resp = team['clients']['manager'].get('/projects/alpha/timesheet.csv?' + query())
    assert resp.status_code == 200 and resp.headers['Content-Type'].startswith('text/csv')
    assert 'alpha-timesheet-2026-11-01-2026-11-30.csv' in resp.headers['Content-Disposition']
    rows = list(csv.reader(io.StringIO(resp.get_data(as_text=True))))
    assert rows[0] == ['Date delivered', 'Task', 'Title', 'Claude hours', 'Person hours', 'Total hours', 'Input tokens',
                       'Output tokens', 'Cache read tokens', 'Cache write tokens', 'Tokens', 'Cost (USD)']
    assert rows[1][:6] == ['2026-11-23', rows[1][1], 'CSV export', '1.50', '0.00', '1.50'] and rows[1][-2:] == ['62600', '1.25']
    assert rows[-1][2] == 'Total'


def test_the_client_copy_shows_tokens_and_cost_only_when_switched_on(app, conn, team):
    delivered(conn, team, **TOKENS)
    manager = team['clients']['manager']
    head = next(csv.reader(io.StringIO(manager.get('/projects/alpha/timesheet.csv?' + query(copy='client')).get_data(as_text=True))))
    assert head == ['Date delivered', 'Task', 'Title', 'Claude hours', 'Person hours', 'Total hours']
    page = manager.get('/projects/alpha/timesheet/client?' + query()).get_data(as_text=True)
    assert 'CSV export' in page and '62,600' not in page and '1.25' not in page
    assert post(team['clients']['manager'], '/projects/alpha/client-shows-tokens', value='1').status_code == 404
    assert post(team['clients']['owner'], '/projects/alpha/client-shows-tokens', value='1').status_code == 302
    assert audit.rows(conn, 'project.client_shows_tokens')[-1]['detail'] == {'from': False, 'to': True}
    head = next(csv.reader(io.StringIO(manager.get('/projects/alpha/timesheet.csv?' + query(copy='client')).get_data(as_text=True))))
    assert head[-1] == 'Tokens'
    assert '62,600' in manager.get('/projects/alpha/timesheet/client?' + query()).get_data(as_text=True)


def test_a_title_that_looks_like_a_formula_is_quoted_and_internal_titles_hidden(app, conn, team):
    delivered(conn, team, title='=HYPERLINK("x") fix src/app.py')
    text = team['clients']['manager'].get('/projects/alpha/timesheet.csv?' + query()).get_data(as_text=True)
    assert list(csv.reader(io.StringIO(text)))[1][2].startswith("'=")
    client = team['clients']['manager'].get('/projects/alpha/timesheet.csv?' + query(copy='client')).get_data(as_text=True)
    assert 'src/app.py' not in client and 'Task ' in client


def test_only_managers_and_above_see_it(app, conn, team):
    delivered(conn, team)
    for who in ('viewer', 'dev'):
        for path in ('/projects/alpha/timesheet', '/projects/alpha/timesheet.csv', '/projects/alpha/timesheet/client'):
            assert team['clients'][who].get(path).status_code == 404, (who, path)
    assert 'Timesheet</a>' in team['clients']['manager'].get('/projects/alpha/tasks').get_data(as_text=True)
    assert 'Timesheet</a>' not in team['clients']['dev'].get('/projects/alpha/tasks').get_data(as_text=True)


def test_a_bad_range_answers_400(app, conn, team):
    manager = team['clients']['manager']
    assert manager.get('/projects/alpha/timesheet?from=2026-11-30&to=2026-11-01').status_code == 400
    assert manager.get('/projects/alpha/timesheet?from=nope').status_code == 400
    assert manager.get('/projects/alpha/timesheet?from=2024-01-01&to=2026-11-30').status_code == 400


def test_the_mcp_tool(app, conn, team):
    delivered(conn, team, **TOKENS)
    out = ok(app, token(conn, 'manager'), 'project_timesheet', project='alpha', **RANGE)
    assert out['totals']['tokens'] == 62600 and out['tasks'][0]['claude_hours'] == '1.50'
    assert 'managers' in refused(app, token(conn, 'dev'), 'project_timesheet', project='alpha')


def test_mcp_usage_becomes_facts():
    assert mcp_runner.usage_facts(dict(TOKENS, seconds=125)) == dict(TOKENS, duration_s=125.0)
    assert mcp_runner.usage_facts(None) == {}
    for bad in ({'input_tokens': -1}, {'input_tokens': 1.5}, {'seconds': 10 ** 9}, {'other': 1}, 'x'):
        try:
            mcp_runner.usage_facts(bad)
        except mcp_runner.ToolError:
            continue
        raise AssertionError(bad)
    assert json.dumps(mcp_runner.USAGE)


def test_deployed_before_init_db_the_pages_and_decisions_still_work(app, conn, team, clock):
    """Code deployed before `python -m central init-db` added person_time: nothing is measured, nothing fails."""
    delivered(conn, team)
    n = under_review(conn, team)
    conn.execute('DROP TABLE person_time')
    conn.commit()
    manager = team['clients']['manager']
    assert manager.get('/projects/alpha/tasks/%d' % n).status_code == 200
    assert post(manager, '/projects/alpha/tasks/%d/decide' % n, decision='approve').status_code == 302
    assert tasks.get(conn, team['alpha']['id'], n)['status'] == 'approved'
    assert {'number': n} in [r['detail'] for r in audit.rows(conn, 'task.plan.approve')]
    page = manager.get('/projects/alpha/timesheet?' + query())
    assert page.status_code == 200 and 'data-person-missing' in page.get_data(as_text=True)
    assert 'data-task=' in page.get_data(as_text=True)
    assert manager.get('/projects/alpha/timesheet.csv?' + query()).status_code == 200
    assert persontime.available(conn) is False


def test_person_time_is_measured_once_the_table_exists(conn):
    assert persontime.available(conn) is True
