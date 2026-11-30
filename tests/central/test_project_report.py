"""Central service: the project report (central task #35, Y8), on five done tasks across three weeks with
hand-computed values."""
import datetime
import json

from central import audit, summary, tasks

from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

MOMENT = datetime.datetime(2026, 11, 30, 12, 0, tzinfo=datetime.timezone.utc)     # a Monday
H = datetime.timedelta(hours=1)


def iso(t):
    return t.strftime('%Y-%m-%dT%H:%M:%SZ')


def task(conn, team, start, hours, facts=None, changes=False, stopped=False):
    row = tasks.create(conn, team['alpha'], team['accounts']['admin'], team['accounts']['dev'], 'T', '', START)
    n, pid, who = row['number'], team['alpha']['id'], team['accounts']['dev']['id']
    events = [('task.create', start, {}), ('task.claim', start + datetime.timedelta(minutes=5), {}),
              ('task.plan.post', start + datetime.timedelta(minutes=10), {})]
    if changes:
        events += [('task.plan.changes', start + datetime.timedelta(minutes=15), {}),
                   ('task.plan.post', start + datetime.timedelta(minutes=20), {})]
    events += [('task.plan.approve', start + datetime.timedelta(minutes=25), {}),
               ('task.claim', start + datetime.timedelta(minutes=30), {})]
    if stopped:
        events += [('task.report', start + datetime.timedelta(minutes=35), {'result': 'stopped'}),
                   ('task.claim', start + datetime.timedelta(minutes=40), {})]
    end = start + hours * H
    events += [('task.report', end - datetime.timedelta(minutes=10), {'result': 'done'}), ('task.done', end, {})]
    for action, t, extra in events:
        audit.record(conn, action, iso(t), account_id=who, project_id=pid, detail={'number': n, **extra})
    conn.execute("UPDATE project_task SET status = 'done', merged_at = ?, facts = ? WHERE id = ?",
                 (iso(end), json.dumps(facts) if facts else None, row['id']))
    conn.commit()
    return n


def blocker(conn, team, n, created, minutes, status):
    conn.execute("INSERT INTO blocker (id, project_id, blocker_id, question, body, status, created_at, updated_at)"
                 " VALUES (?, ?, ?, 'q', '{}', ?, ?, ?)",
                 ('b%d' % n, team['alpha']['id'], 'B-%d' % n, status, iso(created),
                  iso(created + datetime.timedelta(minutes=minutes))))
    conn.commit()


def fixture(conn, team):
    task(conn, team, datetime.datetime(2026, 11, 17, 9, tzinfo=datetime.timezone.utc), 2,
         {'size': 'S', 'cost_usd': 1.0, 'duration_s': 600})
    task(conn, team, datetime.datetime(2026, 11, 24, 9, tzinfo=datetime.timezone.utc), 4,
         {'size': 'S', 'cost_usd': 3.0, 'duration_s': 1800}, changes=True)
    task(conn, team, datetime.datetime(2026, 11, 25, 9, tzinfo=datetime.timezone.utc), 1,
         {'size': 'M', 'cost_usd': 2.0, 'duration_s': 1200}, stopped=True)
    task(conn, team, datetime.datetime(2026, 11, 30, 6, tzinfo=datetime.timezone.utc), 3,
         {'size': 'M', 'cost_usd': 4.0, 'duration_s': 2400})
    task(conn, team, datetime.datetime(2026, 11, 30, 1, tzinfo=datetime.timezone.utc), 5)
    blocker(conn, team, 1, MOMENT - 3 * H, 30, 'RESUMED')
    blocker(conn, team, 2, MOMENT - 3 * H, 90, 'CLOSED')
    blocker(conn, team, 3, MOMENT - 3 * H, 500, 'OPEN')


def test_the_report_matches_hand_computed_values(conn, team):
    fixture(conn, team)
    r = summary.report(conn, team['alpha'], MOMENT)
    weeks = {w['start']: w['count'] for w in r['weeks']}
    assert len(r['weeks']) == 12 and weeks['2026-11-16'] == 1 and weeks['2026-11-23'] == 2 and weeks['2026-11-30'] == 2
    assert sum(weeks.values()) == 5 and weeks['2026-09-14'] == 0
    assert r['done'] == 5 and r['cycle'] == 3 * 3600
    phases = {p['key']: p['median'] for p in r['phases']}
    assert phases['queued'] == 300 and phases['merge'] == 600 and phases['deploy'] is None
    assert phases['review'] == 900                                    # 15, 5+5 (two rounds: 10 in total), 15, 15, 15 min
    sizes = {s['size']: s for s in r['sizes']}
    assert (sizes['S']['count'], sizes['S']['cost'], sizes['S']['duration']) == (2, 2.0, 1200)
    assert (sizes['M']['count'], sizes['M']['cost'], sizes['M']['duration']) == (2, 3.0, 1800)
    assert sizes['unsized']['count'] == 1 and sizes['unsized']['cost'] is None
    assert [s['size'] for s in r['sizes']] == ['S', 'M', 'unsized']
    assert r['rework'] == 0.4 and r['rework_count'] == 2
    assert r['blockers'] == 3600 and r['blockers_count'] == 2


def test_the_page_shows_the_report(app, conn, team):
    fixture(conn, team)
    app.config['CLOCK'].now = MOMENT
    from .test_access import signed_in
    client = signed_in(app, 'viewer@example.com')
    text = client.get('/projects/alpha/report').get_data(as_text=True)
    assert 'Median from created to deployed (or merged): 3 h' in text and 'Rework rate: 40%' in text
    assert 'data-size="S"' in text and '$2.00' in text and 'Median blocker answer time: 1 h' in text
    board = team['clients']['viewer'].get('/projects/alpha/tasks').get_data(as_text=True)
    assert '/projects/alpha/report' in board


def test_a_project_with_no_done_tasks_shows_zeros(app, conn, team):
    r = summary.report(conn, team['alpha'], MOMENT)
    assert r['done'] == 0 and all(w['count'] == 0 for w in r['weeks']) and r['cycle'] is None and r['rework'] is None
    text = team['clients']['viewer'].get('/projects/alpha/report').get_data(as_text=True)
    assert 'Rework rate: 0%' in text and 'No done tasks yet.' in text


def test_someone_outside_the_project_gets_404(app, conn, team):
    from central import accounts
    from .test_access import PW, signed_in
    accounts.create(conn, 'stranger@example.com', PW)
    assert signed_in(app, 'stranger@example.com').get('/projects/alpha/report').status_code == 404
