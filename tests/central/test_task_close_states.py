"""Central service: Done elsewhere and Closed, not done are separate end states."""
from central import audit, mywork, shell, tasks

from .test_tasks import add, api, clock, decide, plan, post, take, team  # noqa: F401  (fixtures)
from .test_repo_url import conn, world  # noqa: F401  (fixtures)

PR = 'https://github.com/flexsin/app/pull/7'


def close(team, n, who='dev', **form):
    return post(team['clients'][who], '/projects/alpha/tasks/%d/close' % n, confirm='1', **form)


def row(conn, team, n):
    return tasks.get(conn, team['alpha']['id'], n)


def test_done_elsewhere_needs_an_https_pr_link(team, conn):
    n = add(team)
    for bad in ('', 'http://x/pull/1', 'github.com/pull/1', 'https://'):
        assert close(team, n, **{'as': 'done_elsewhere', 'pr_url': bad}).status_code == 400
    assert row(conn, team, n)['status'] == 'open'
    assert close(team, n, **{'as': 'done_elsewhere', 'pr_url': PR}).status_code == 302
    r = row(conn, team, n)
    assert (r['status'], r['pr_url'], r['claim_id']) == ('done_elsewhere', PR, None)
    assert audit.rows(conn, 'task.close')[0]['detail']['as'] == 'done_elsewhere'
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % n).get_data(as_text=True)
    assert 'Done elsewhere' in page and PR in page


def test_closed_needs_a_reason_and_a_plan_reject_stays_rejected(app, team, conn):
    n = add(team)
    assert close(team, n, **{'as': 'closed', 'reason': ' '}).status_code == 400
    assert close(team, n, **{'as': 'closed', 'reason': 'Not ours'}).status_code == 302
    assert row(conn, team, n)['status'] == 'closed'
    assert audit.rows(conn, 'task.close')[0]['detail']['as'] == 'closed'
    m = add(team, title='Other')
    plan(app, team, m, take(app, team)['claim'])
    decide(team, m, 'reject')
    assert row(conn, team, m)['status'] == 'rejected'


def test_the_api_closes_both_ways(app, team, conn):
    a, b = add(team), add(team, title='Second')
    path = '/api/v1/tasks/%d/close'
    assert api(app, 'POST', path % a, team['token']['dev'], {'as': 'done_elsewhere'}).status_code == 400
    resp = api(app, 'POST', path % a, team['token']['dev'], {'as': 'done_elsewhere', 'pr_url': PR})
    assert resp.status_code == 200 and resp.get_json()['task']['status'] == 'done_elsewhere'
    assert api(app, 'POST', path % b, team['token']['viewer'], {'reason': 'x'}).status_code == 403
    assert api(app, 'POST', path % b, team['token']['dev'], {}).status_code == 400
    assert api(app, 'POST', path % b, team['token']['dev'], {'reason': 'Dropped'}).get_json()['task']['status'] == 'closed'
    assert api(app, 'POST', path % b, team['token']['dev'], {'reason': 'Again'}).status_code == 409


def test_history_and_my_work_count_each_correctly(team, conn, clock):
    a, b = add(team), add(team, title='Second')
    close(team, a, **{'as': 'done_elsewhere', 'pr_url': PR})
    close(team, b, **{'as': 'closed', 'reason': 'Dropped'})
    client = team['clients']['dev']
    done = client.get('/projects/alpha/tasks?view=list&state=done').get_data(as_text=True)
    assert 'CSV export' in done and 'Second' not in done
    closed = client.get('/projects/alpha/tasks?view=list&state=closed').get_data(as_text=True)
    assert 'Second' in closed and 'CSV export' not in closed
    board = client.get('/projects/alpha/tasks?view=board&feed=history').get_data(as_text=True)
    assert '1 task is done.' in board and '1 was closed, not done.' in board
    assert 'Done elsewhere' in board and 'Closed' in board
    got = mywork.collect(conn, team['accounts']['dev'], clock.now)
    assert [t['title'] for t in got['done']] == ['CSV export'] and got['mine'] == []


def test_the_activity_sentences(team, conn):
    a = add(team)
    close(team, a, **{'as': 'done_elsewhere', 'pr_url': PR, 'reason': 'Merged by hand'})
    rows = audit.rows(conn, 'task.close')
    text = shell._sentence(dict(rows[0], email='dev@example.com', name=None), 'alpha')['text']
    assert 'done elsewhere' in text and 'Merged by hand' in text
