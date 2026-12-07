"""My timesheet (mytime.py, central task T-56): finished to-dos and tasks are recorded by themselves for each person."""
import datetime

import pytest

from central import accounts, db as dbmod, mytime, projects, tasks, todos

from .test_access import post
from .test_mcp import acct, ok, refused, token
from .test_my_work import building_task
from .test_repo_url import PW, conn, signed_in, world  # noqa: F401  (fixtures)
from .test_tasks import START, add, api, clock, team  # noqa: F401  (fixtures)

PR = 'https://github.com/x/y/pull/1'


def entries(conn, who='dev'):
    conn.rollback()
    return conn.query('SELECT * FROM time_entry WHERE account_id = ? ORDER BY done_at, kind, number', (acct(conn, who)['id'],))


def brief(conn, who='dev'):
    return [(r['kind'], r['title'], r['minutes'], r['basis']) for r in entries(conn, who)]


def done(conn, title, who='dev', at=START, est=None):
    a = acct(conn, who)
    n = todos.create(conn, a, title, at)['number']
    if est:
        todos.update(conn, a, n, {'est': '%dm' % est}, at)
    todos.set_status(conn, a, n, 'done', at)
    return n


def text(client, path='/timesheet'):
    resp = client.get(path)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp.get_data(as_text=True)


def drop_table(conn):
    conn.execute('DROP TABLE time_entry')
    conn.commit()


# ---------- what is recorded ----------

def test_a_done_todo_is_recorded_once_and_reopening_removes_it(team, conn):
    dev = acct(conn, 'dev')
    n = done(conn, 'Demo', est=90)
    todos.set_status(conn, dev, n, 'done', START)
    assert brief(conn) == [('todo', 'Demo', 90, 'estimate')]
    todos.set_status(conn, dev, n, 'doing', START)
    assert brief(conn) == []
    todos.set_status(conn, dev, n, 'done', START)
    todos.set_status(conn, dev, n, 'dropped', START, reason='not needed')
    assert brief(conn) == []


def test_a_todo_done_on_the_page_is_recorded(team, conn):
    n = todos.create(conn, acct(conn, 'dev'), 'Call', START)['number']
    post(team['clients']['dev'], '/todos/%d/done' % n)
    assert brief(conn) == [('todo', 'Call', None, None)]


def test_a_dropped_todo_is_not_recorded(team, conn):
    dev = acct(conn, 'dev')
    n = todos.create(conn, dev, 'Idea', START)['number']
    todos.set_status(conn, dev, n, 'dropped', START, reason='no')
    mytime.catch_up(conn, dev)
    assert brief(conn) == []


def test_the_record_outlives_the_todo_and_the_project(team, conn):
    n = done(conn, 'Demo')
    todos.delete(conn, acct(conn, 'dev'), n)
    t = add(team)
    post(team['clients']['dev'], '/projects/alpha/tasks/%d/close' % t, **{'as': 'done_elsewhere', 'pr_url': PR, 'confirm': '1'})
    row = [r for r in entries(conn) if r['kind'] == 'task'][0]
    assert row['project_name'] == team['alpha']['name']
    projects.delete(conn, team['alpha']['id'])
    conn.commit()
    page = text(team['clients']['dev'])
    assert 'Demo' in page and 'CSV export' in page and row['project_name'] in page


def test_a_task_reported_done_counts_claudes_time_for_its_assignee(app, team, conn):
    n, claim = building_task(app, team)
    resp = api(app, 'POST', '/api/v1/tasks/%d/report' % n, team['token']['dev'],
               {'claim': claim, 'result': 'done', 'pr_url': PR, 'facts': {'duration_s': 1800}})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    assert brief(conn) == [('task', 'CSV export', 30, 'claude')]
    assert brief(conn, 'owner') == []
    row = tasks.get(conn, team['alpha']['id'], n)
    mytime.task_done(conn, team['alpha'], row['id'], None, START)
    conn.commit()
    assert len(entries(conn)) == 1


def test_a_stopped_task_is_not_recorded(app, team, conn):
    n, claim = building_task(app, team)
    tasks.report(conn, team['alpha'], n, claim, 'stopped', None, None, 'later', START)
    assert brief(conn) == []


def test_a_merged_task_uses_its_estimate(team, conn):
    n = add(team, est='2h')
    tasks.mark_done(conn, team['alpha'], tasks.get(conn, team['alpha']['id'], n), None, START)
    conn.commit()
    assert brief(conn) == [('task', 'CSV export', 120, 'estimate')]


def test_a_closed_task_is_not_recorded(team, conn):
    n = add(team)
    post(team['clients']['dev'], '/projects/alpha/tasks/%d/close' % n, **{'as': 'closed', 'reason': 'no', 'confirm': '1'})
    mytime.catch_up(conn, acct(conn, 'dev'))
    assert tasks.get(conn, team['alpha']['id'], n)['status'] == 'closed' and brief(conn) == []


def test_a_pool_task_done_elsewhere_counts_for_who_marked_it(team, conn):
    n = add(team)
    conn.execute('UPDATE project_task SET assignee_id = NULL')
    conn.commit()
    tasks.close(conn, team['alpha'], tasks.get(conn, team['alpha']['id'], n), acct(conn, 'manager'), '', START,
                as_='done_elsewhere', pr_url=PR)
    conn.commit()
    assert brief(conn) == [] and brief(conn, 'manager') == [('task', 'CSV export', None, None)]


# ---------- before init-db, and catching up ----------

def test_work_goes_on_before_init_db_and_is_caught_up_after(app, team, conn):
    drop_table(conn)
    done(conn, 'Demo', est=60)
    n = add(team)
    tasks.close(conn, team['alpha'], tasks.get(conn, team['alpha']['id'], n), acct(conn, 'dev'), '', START,
                as_='done_elsewhere', pr_url=PR)
    conn.commit()
    dev = team['clients']['dev']
    assert 'init-db' in text(dev) and dev.get('/my').status_code == 200
    assert 'init-db' in str(refused(app, token(conn, 'dev'), 'my_timesheet'))
    with open(dbmod.SCHEMA_PATH, encoding='utf-8') as f:
        conn.executescript(f.read())
    conn.commit()
    page = text(dev)
    assert 'Demo' in page and 'CSV export' in page
    text(dev)
    assert sorted(brief(conn)) == [('task', 'CSV export', None, None), ('todo', 'Demo', 60, 'estimate')]


def test_catch_up_dates_a_task_by_its_done_report(app, team, conn, clock):
    n, claim = building_task(app, team)
    api(app, 'POST', '/api/v1/tasks/%d/report' % n, team['token']['dev'], {'claim': claim, 'result': 'done', 'pr_url': PR})
    first = entries(conn)[0]['done_at']
    conn.execute('DELETE FROM time_entry')
    conn.execute("UPDATE project_task SET updated_at = '2030-01-01T00:00:00Z'")
    conn.commit()
    mytime.catch_up(conn, acct(conn, 'dev'))
    assert entries(conn)[0]['done_at'] == first


# ---------- the page ----------

def test_everyone_has_their_own_and_sees_only_it(app, team, conn):
    accounts.create(conn, 'solo@example.com', PW)                       # on no project
    done(conn, 'Solo work', who='solo')
    done(conn, 'Private demo')
    assert 'Solo work' in text(signed_in(app, 'solo@example.com'))
    assert 'Private demo' in text(team['clients']['dev'])
    for who in ('admin', 'owner', 'manager', 'viewer'):
        page = text(team['clients'][who])
        assert 'Private demo' not in page and 'Nothing finished' in page
    eid = entries(conn)[0]['id']
    assert post(team['clients']['admin'], '/timesheet/%s/hours' % eid, hours='5').status_code == 404
    assert entries(conn)[0]['minutes'] is None
    assert app.test_client().get('/timesheet').status_code == 302


def test_days_range_and_totals(team, conn):
    old = START - datetime.timedelta(days=60)
    done(conn, 'Old one', at=old, est=30)
    done(conn, 'One', est=60)
    done(conn, 'Two', est=30)
    dev = team['clients']['dev']
    page = text(dev)
    assert '1 h 30 min</strong> on 2 finished items' in page and 'Old one' not in page
    day = old.date().isoformat()
    page = text(dev, '/timesheet?from=%s&to=%s' % (day, day))
    assert 'Old one' in page and 'on 1 finished item' in page and 'data-day="%s"' % day in page
    assert dev.get('/timesheet?from=2026-02-30').status_code == 400
    assert dev.get('/timesheet?from=2026-02-10&to=2026-02-01').status_code == 400


@pytest.mark.parametrize('offset, want', [(330, '2026-11-11'), (0, '2026-11-10'), (-600, '2026-11-10')])
def test_days_are_the_persons_own(team, conn, offset, want):
    done(conn, 'Late', at=datetime.datetime(2026, 11, 10, 20, 0, tzinfo=datetime.timezone.utc))
    d = datetime.date.fromisoformat(want)
    s = mytime.sheet(conn, acct(conn, 'dev'), d, d, offset)
    assert [x['date'] for x in s['days']] == [want]


def test_hours_are_corrected_on_the_page(team, conn):
    done(conn, 'Demo', est=60)
    eid = entries(conn)[0]['id']
    dev, url = team['clients']['dev'], '/timesheet/%s/hours' % eid
    assert post(dev, url, hours='1h30m').status_code == 302
    assert brief(conn) == [('todo', 'Demo', 90, 'set')] and 'set by you' in text(dev)
    assert 'error=' in post(dev, url, hours='soon').headers['Location']
    post(dev, url, hours='')
    assert brief(conn) == [('todo', 'Demo', None, None)]
    assert dev.post(url, data={'hours': '3'}).status_code in (400, 403)      # no CSRF token


def test_csv(team, conn):
    done(conn, '=HYPERLINK("x")', est=90)
    resp = team['clients']['dev'].get('/timesheet.csv')
    rows = resp.get_data(as_text=True).split('\r\n')
    assert resp.headers['Content-Type'].startswith('text/csv') and 'attachment' in resp.headers['Content-Disposition']
    assert rows[0].startswith('Date,Kind,Number') and '"\'=HYPERLINK' in rows[1] and '1.50,estimate' in rows[1]
    assert 'Total,,1.50' in rows[2]


# ---------- MCP ----------

def test_mcp_reads_and_corrects_only_your_own(app, team, conn):
    done(conn, 'Demo', est=60)
    mine, other = token(conn, 'dev'), token(conn, 'owner')
    out = ok(app, mine, 'my_timesheet')
    e = out['days'][0]['entries'][0]
    assert out['total_hours'] == 1 and (e['title'], e['hours'], e['hours_from']) == ('Demo', 1, 'estimate')
    assert ok(app, other, 'my_timesheet')['days'] == []
    refused(app, other, 'set_timesheet_hours', id=e['id'], hours='4')
    refused(app, mine, 'set_timesheet_hours', id=e['id'], hours='soon')
    assert ok(app, mine, 'set_timesheet_hours', id=e['id'], hours='2.5')['hours'] == 2.5
    refused(app, mine, 'my_timesheet', **{'from': 'x'})


# ---------- the team timesheet (site admins) ----------

def test_only_admins_see_the_team_timesheet(team, conn):
    for who in ('dev', 'owner', 'manager'):
        c = team['clients'][who]
        assert c.get('/admin/timesheets').status_code == 404
        assert c.get('/admin/timesheets.csv').status_code == 404
        assert c.get('/admin/timesheets/%s' % acct(conn, 'admin')['id']).status_code == 404
        assert 'Team timesheet' not in text(c, '/timesheet')
    assert 'Team timesheet' in text(team['clients']['admin'], '/timesheet')


def test_the_team_timesheet_lists_every_member_busiest_first(team, conn):
    done(conn, 'Demo', est=90)
    done(conn, 'Call', who='owner', est=30)
    done(conn, 'Notes', who='owner')
    page = text(team['clients']['admin'], '/admin/timesheets')
    dev, owner = acct(conn, 'dev')['id'], acct(conn, 'owner')['id']
    assert page.index('data-member="%s"' % dev) < page.index('data-member="%s"' % owner)
    assert 'data-member="%s"' % acct(conn, 'viewer')['id'] in page       # no work yet: still listed
    assert '2 h' in page and 'on 3 finished items' in page and '1 with no hours yet' in page


def test_the_team_timesheet_catches_up_finished_work(team, conn):
    done(conn, 'Demo', est=60)
    conn.execute('DELETE FROM time_entry')
    conn.commit()
    assert '1 h' in text(team['clients']['admin'], '/admin/timesheets')
    assert brief(conn) == [('todo', 'Demo', 60, 'estimate')]


def test_an_admin_reads_a_member_sheet_but_cannot_correct_it(team, conn):
    done(conn, 'Demo', est=90)
    dev = acct(conn, 'dev')
    page = text(team['clients']['admin'], '/admin/timesheets/%s' % dev['id'])
    assert 'Demo' in page and '1 h 30 min' in page and 'Read only' in page and 'name="hours"' not in page
    eid = entries(conn)[0]['id']
    post(team['clients']['admin'], '/timesheet/%s/hours' % eid, hours='9')
    assert brief(conn) == [('todo', 'Demo', 90, 'estimate')]
    seen = conn.query("SELECT * FROM audit WHERE action = 'timesheet.view'")
    assert len(seen) == 1 and seen[0]['account_id'] == acct(conn, 'admin')['id'] and dev['id'] in seen[0]['detail']
    assert team['clients']['admin'].get('/admin/timesheets/nobody').status_code == 404
    assert team['clients']['admin'].get('/admin/timesheets?from=x').status_code == 400


def test_the_team_csv_has_a_person_column(team, conn):
    done(conn, 'Demo', est=90)
    done(conn, '=cmd()', who='owner', est=30)
    resp = team['clients']['admin'].get('/admin/timesheets.csv')
    rows = resp.get_data(as_text=True).split('\r\n')
    assert resp.headers['Content-Type'].startswith('text/csv') and 'team-timesheet-' in resp.headers['Content-Disposition']
    assert rows[0].startswith('Person,Email,Date,Kind')
    assert any('dev@example.com' in r and 'Demo' in r and '1.50' in r for r in rows)
    assert any("'=cmd()" in r for r in rows)
    assert rows[-2].endswith('Total,,2.00,')


def test_the_team_timesheet_before_init_db(team, conn):
    drop_table(conn)
    assert 'init-db' in text(team['clients']['admin'], '/admin/timesheets')
    assert team['clients']['admin'].get('/admin/timesheets.csv').status_code == 404


def test_mcp_team_timesheet_is_for_admins(app, team, conn):
    done(conn, 'Demo', est=60)
    refused(app, token(conn, 'owner'), 'team_timesheet')
    admin = token(conn, 'admin')
    out = ok(app, admin, 'team_timesheet')
    assert out['total_hours'] == 1 and out['people'][0]['email'] == 'dev@example.com' and out['people'][0]['hours'] == 1
    one = ok(app, admin, 'team_timesheet', email='dev@example.com')
    assert one['email'] == 'dev@example.com' and one['days'][0]['entries'][0]['title'] == 'Demo'
    refused(app, admin, 'team_timesheet', email='ghost@example.com')
    refused(app, admin, 'team_timesheet', **{'from': 'x'})
