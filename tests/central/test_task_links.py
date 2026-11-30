"""Central service: follow-up, duplicate and depends-on links between tasks of one project (page and API)."""
from central import audit, tasks

from .test_tasks import add, api, clock, post, team  # noqa: F401  (fixtures)
from .test_repo_url import conn, world  # noqa: F401  (fixtures)


def task(conn, team, n):
    return tasks.get(conn, team['alpha']['id'], n)


def test_a_link_shows_on_both_tasks(team, conn):
    first = add(team, 'First')
    second = add(team, 'Second', follow_up_of=str(first), depends_on=str(first))
    assert task(conn, team, second)['follow_up_of'] == first
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % second).get_data(as_text=True)
    assert 'Follow-up of' in page and 'Depends on' in page and 'T-%d First' % first in page
    other = team['clients']['dev'].get('/projects/alpha/tasks/%d' % first).get_data(as_text=True)
    assert 'Follow-ups' in other and 'Needed by' in other and 'T-%d Second' % second in other


def test_a_duplicate_closes_when_created_and_when_edited(team, conn):
    first = add(team, 'First')
    dup = add(team, 'Same again', duplicate_of=str(first))
    row = task(conn, team, dup)
    assert (row['status'], row['note'], row['duplicate_of']) == ('closed', 'Duplicate of T-%d' % first, first)
    assert audit.rows(conn, 'task.close')[0]['detail']['reason'] == 'Duplicate of T-%d' % first
    third = add(team, 'Third')
    resp = post(team['clients']['dev'], '/projects/alpha/tasks/%d/edit' % third, title='Third', description='Export the table as CSV.',
                duplicate_of='#%d' % first, follow_up_of='', depends_on='')
    assert resp.status_code == 302
    row = task(conn, team, third)
    assert (row['status'], row['note']) == ('closed', 'Duplicate of T-%d' % first)
    assert any(r['detail']['number'] == third for r in audit.rows(conn, 'task.close'))
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % first).get_data(as_text=True)
    assert 'Duplicates' in page


def test_links_to_other_projects_or_to_itself_are_refused(team, conn, app):
    n = add(team, 'Mine')
    resp = post(team['clients']['dev'], '/projects/alpha/tasks', title='X', description='d', follow_up_of='999')
    assert resp.status_code == 400
    resp = post(team['clients']['dev'], '/projects/alpha/tasks', title='X', description='d', duplicate_of='abc')
    assert resp.status_code == 400
    token = team['token']['dev']
    assert api(app, 'PATCH', '/api/v1/tasks/%d' % n, token, {'follow_up_of': n}).status_code == 400
    assert api(app, 'PATCH', '/api/v1/tasks/%d' % n, token, {'duplicate_of': n}).status_code == 400
    assert api(app, 'PATCH', '/api/v1/tasks/%d' % n, token, {'depends_on': [n]}).status_code == 400
    assert api(app, 'PATCH', '/api/v1/tasks/%d' % n, token, {'depends_on': [999]}).status_code == 400
    assert task(conn, team, n)['status'] == 'open'


def test_the_api_creates_and_edits_links(app, team, conn):
    a, b = add(team, 'A'), add(team, 'B')
    token = team['token']['dev']
    resp = api(app, 'POST', '/api/v1/tasks', token, {'title': 'C', 'approval': 'open', 'follow_up_of': a, 'depends_on': [a, b]})
    assert resp.status_code == 200
    made = resp.get_json()['task']
    assert made['follow_up_of'] == a and made['depends_on'] == [a, b] and made['duplicate_of'] is None
    resp = api(app, 'PATCH', '/api/v1/tasks/%d' % made['number'], token, {'depends_on': [b], 'follow_up_of': None})
    assert resp.status_code == 200
    got = resp.get_json()['task']
    assert got['depends_on'] == [b] and got['follow_up_of'] is None
    resp = api(app, 'PATCH', '/api/v1/tasks/%d' % made['number'], token, {'duplicate_of': a})
    assert resp.get_json()['task']['status'] == 'closed'
    assert api(app, 'PATCH', '/api/v1/tasks/%d' % made['number'], token, {'duplicate_of': b}).status_code == 409


def test_the_added_columns_include_the_links(conn):
    from central import db
    assert ('project_task', 'follow_up_of', 'INTEGER') in db.COLUMNS_ADDED
    assert ('project_task', 'duplicate_of', 'INTEGER') in db.COLUMNS_ADDED
