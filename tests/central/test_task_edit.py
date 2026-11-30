"""Central service: editing a task's title and description from the page and the API."""
from central import audit, shell, tasks

from .test_tasks import add, api, clock, post, team  # noqa: F401  (fixtures)
from .test_repo_url import conn, world  # noqa: F401  (fixtures)


def test_the_assignee_edits_from_the_page(team, conn):
    n = add(team)
    resp = post(team['clients']['dev'], '/projects/alpha/tasks/%d/edit' % n, title='CSV download', description='New text.')
    assert resp.status_code == 302
    row = tasks.get(conn, team['alpha']['id'], n)
    assert (row['title'], row['description']) == ('CSV download', 'New text.')
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % n).get_data(as_text=True)
    assert 'Edit title and description' in page and 'CSV download' in page


def test_a_manager_may_edit_and_the_audit_and_activity_exist(team, conn):
    n = add(team)
    assert post(team['clients']['manager'], '/projects/alpha/tasks/%d/edit' % n, title='CSV export',
                description='Changed.').status_code == 302
    rows = audit.rows(conn, 'task.edit')
    assert len(rows) == 1
    detail = rows[0]['detail']
    assert detail['number'] == n and detail['fields'] == ['description']
    assert detail['from'] == {'description': 'Export the table as CSV.'} and detail['to'] == {'description': 'Changed.'}
    sentence = shell._sentence(dict(rows[0], email='manager@example.com', name=None), 'alpha')
    assert 'edited the description of task T-%d' % n in sentence['text']


def test_a_viewer_gets_404_on_the_page_and_no_form(team, conn):
    n = add(team)
    assert post(team['clients']['viewer'], '/projects/alpha/tasks/%d/edit' % n, title='x').status_code == 404
    assert 'Edit title and description' not in team['clients']['viewer'].get('/projects/alpha/tasks/%d' % n).get_data(as_text=True)
    assert tasks.get(conn, team['alpha']['id'], n)['title'] == 'CSV export'


def test_the_api_edits_and_refuses_others(app, team, conn):
    n = add(team)
    resp = api(app, 'PATCH', '/api/v1/tasks/%d' % n, team['token']['dev'], {'title': 'Export CSV'})
    assert resp.status_code == 200 and resp.get_json()['task']['title'] == 'Export CSV'
    assert api(app, 'PATCH', '/api/v1/tasks/%d' % n, team['token']['viewer'], {'title': 'x'}).status_code == 403
    assert api(app, 'PATCH', '/api/v1/tasks/%d' % n, team['token']['dev'], {'title': ' '}).status_code == 400
    assert api(app, 'PATCH', '/api/v1/tasks/%d' % n, team['token']['dev'], {'title': 'Export CSV'}).status_code == 400
    assert api(app, 'PATCH', '/api/v1/tasks/99', team['token']['dev'], {'title': 'x'}).status_code == 404
    assert tasks.get(conn, team['alpha']['id'], n)['title'] == 'Export CSV'
    assert audit.rows(conn, 'task.edit')[0]['detail']['via'] == 'api'
