"""Central service: a revocable client link per done task (central task #35, Y7)."""
import hashlib
import re

from central import audit

from .test_access import new_client, post
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_summary import assert_no_leaks, done_task
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)


def links_on(team, value='1'):
    assert post(team['clients']['owner'], '/projects/alpha/client-links', value=value).status_code == 302


def make_link(team, n, who='manager'):
    resp = post(team['clients'][who], '/projects/alpha/tasks/%d/share' % n, confirm='1')
    return resp


def link_of(resp):
    m = re.search(r'value="(https?://[^"]+/share/([^"]+))"', resp.get_data(as_text=True))
    return m.group(1), m.group(2)


def test_switch_off_answers_403(app, conn, team):
    row = done_task(conn, team)
    assert make_link(team, row['number']).status_code == 403


def test_a_manager_makes_a_link_stored_only_as_a_hash(app, conn, team):
    row = done_task(conn, team)
    links_on(team)
    resp = make_link(team, row['number'])
    assert resp.status_code == 200
    url, token = link_of(resp)
    stored = conn.query('SELECT token_hash FROM task_share')
    assert stored == [{'token_hash': hashlib.sha256(token.encode()).hexdigest()}]
    assert token not in str(conn.query('SELECT * FROM task_share')) and token not in str(audit.rows(conn))
    assert audit.rows(conn, 'task.share')[-1]['detail'] == {'number': row['number']}


def test_signed_out_the_link_shows_only_the_client_view(app, conn, team):
    row = done_task(conn, team)
    links_on(team)
    _, token = link_of(make_link(team, row['number']))
    resp = new_client(app).get('/share/' + token)
    assert resp.status_code == 200 and resp.headers['Cache-Control'] == 'no-store'
    text = resp.get_data(as_text=True)
    body = text.split('<main', 1)[1]
    assert 'You can now export the table as CSV.' in body and 'Status: <strong>live</strong>' in body
    assert_no_leaks(body)


def test_revoked_or_switched_off_links_answer_404(app, conn, team):
    row = done_task(conn, team)
    links_on(team)
    _, token = link_of(make_link(team, row['number']))
    links_on(team, '0')
    assert new_client(app).get('/share/' + token).status_code == 404
    links_on(team, '1')
    assert new_client(app).get('/share/' + token).status_code == 200
    assert post(team['clients']['manager'], '/projects/alpha/tasks/%d/share/revoke' % row['number'],
                confirm='1').status_code == 302
    assert new_client(app).get('/share/' + token).status_code == 404
    assert new_client(app).get('/share/not-a-token').status_code == 404
    assert audit.rows(conn, 'task.share.revoke')[-1]['detail'] == {'number': row['number'], 'links': 1}


def test_the_31st_request_in_a_minute_answers_429(app, conn, team):
    row = done_task(conn, team)
    links_on(team)
    _, token = link_of(make_link(team, row['number']))
    c = new_client(app)
    codes = [c.get('/share/' + token).status_code for _ in range(31)]
    assert codes[:30] == [200] * 30 and codes[30] == 429


def test_a_viewer_cannot_create_or_revoke(app, conn, team):
    row = done_task(conn, team)
    links_on(team)
    assert make_link(team, row['number'], who='viewer').status_code == 404
    assert post(team['clients']['viewer'], '/projects/alpha/tasks/%d/share/revoke' % row['number'],
                confirm='1').status_code == 404
    assert post(team['clients']['manager'], '/projects/alpha/client-links', value='0').status_code == 404


def test_nothing_happens_without_confirmation(app, conn, team):
    row = done_task(conn, team)
    links_on(team)
    resp = post(team['clients']['manager'], '/projects/alpha/tasks/%d/share' % row['number'])
    assert resp.status_code == 200 and conn.query('SELECT * FROM task_share') == []


def test_init_db_adds_the_table_and_columns():
    from central import db
    assert 'task_share' in db.TABLES
    assert ('project', 'client_links', 'INTEGER NOT NULL DEFAULT 0') in db.COLUMNS_ADDED
    assert ('project', 'client_shows_cost', 'INTEGER NOT NULL DEFAULT 0') in db.COLUMNS_ADDED
