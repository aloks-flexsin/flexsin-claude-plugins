"""Central service: one title rule for every way of adding a task (page, API, supervisor, runner CLI)."""
import pytest

from central import tasks

from .test_tasks import add, api, clock, post, team  # noqa: F401  (fixtures)
from .test_repo_url import conn, world  # noqa: F401  (fixtures)


@pytest.mark.parametrize('raw, clean', [
    ('#14 : Approve�', '14 : Approve'),
    ('#19 �0010)"', '19 0010'),
    ('  "export the CSV table  ', 'Export the CSV table'),
    ('Fix the login redirect.', 'Fix the login redirect'),
    ('Add (optional) filters', 'Add (optional) filters'),
])
def test_clean_title_trims_the_edges(raw, clean):
    assert tasks.clean_title(raw)[0] == clean


@pytest.mark.parametrize('raw', [
    'x' * 71,
    "I'm going to look at the login page",
    'I will fix it',
    'Let me check the export',
    'Now I add the filter',
    'Sure, adding the filter',
    'Okay so the export works',
    'The export now handles every column of the table.',
    '#:�',
])
def test_clean_title_refuses(raw):
    with pytest.raises(tasks.TaskError):
        tasks.clean_title(raw)


def test_the_limit_and_chatter_reasons_are_plain():
    with pytest.raises(tasks.TaskError, match='description'):
        tasks.clean_title('word ' * 20)
    with pytest.raises(tasks.TaskError, match='chatter'):
        tasks.clean_title('Sure thing')
    assert tasks.clean_title('x' * 70)[0] == 'X' + 'x' * 69
    assert tasks.clean_title('Surely the login works')[0] == 'Surely the login works'     # not "Sure"
    assert tasks.clean_title('I18n for the export page')[0] == 'I18n for the export page'


def test_clean_title_warns():
    assert tasks.clean_title('UI UX')[1] and tasks.clean_title('fix')[1] and tasks.clean_title('Update')[1]
    assert len(tasks.clean_title('CSV export')[1]) == 1
    assert tasks.clean_title('Export the table as CSV')[1] == []


def test_the_page_cleans_and_shows_the_warning(team, conn):
    resp = post(team['clients']['dev'], '/projects/alpha/tasks', title='"approve�', description='d')
    assert resp.status_code == 302 and 'warn=' in resp.headers['Location']
    n = int(resp.headers['Location'].split('?', 1)[0].rsplit('/', 1)[1])
    assert tasks.get(conn, team['alpha']['id'], n)['title'] == 'Approve'
    page = team['clients']['dev'].get(resp.headers['Location']).get_data(as_text=True)
    assert 'under three words' in page
    ok = post(team['clients']['dev'], '/projects/alpha/tasks', title='Export the table as CSV', description='d')
    assert 'warn=' not in ok.headers['Location']


def test_the_page_refuses_a_long_title_and_keeps_the_form(team, conn):
    resp = post(team['clients']['dev'], '/projects/alpha/tasks', title='x' * 71, description='keep me')
    assert resp.status_code == 400
    text = resp.get_data(as_text=True)
    assert 'put the detail in the description' in text and 'keep me' in text


def test_edit_cleans_the_title_too(team, conn):
    n = add(team)
    resp = post(team['clients']['dev'], '/projects/alpha/tasks/%d/edit' % n, title='"csv download for the table')
    assert resp.status_code == 302
    assert tasks.get(conn, team['alpha']['id'], n)['title'] == 'Csv download for the table'
    bad = post(team['clients']['dev'], '/projects/alpha/tasks/%d/edit' % n, title='Let me look at this')
    assert bad.status_code == 400


def test_the_api_returns_warnings_and_refusals(app, team, conn):
    made = api(app, 'POST', '/api/v1/tasks', team['token']['dev'], {'approval': 'open', 'title': 'UI UX'})
    assert made.status_code == 200
    body = made.get_json()
    assert body['task']['title'] == 'UI UX' and len(body['warnings']) == 1
    good = api(app, 'POST', '/api/v1/tasks', team['token']['dev'], {'approval': 'open', 'title': 'Export the table as CSV'})
    assert good.get_json()['warnings'] == []
    refused = api(app, 'POST', '/api/v1/tasks', team['token']['dev'], {'approval': 'open', 'title': 'y' * 71})
    assert refused.status_code == 400 and 'description' in refused.get_json()['error']
    n = body['task']['number']
    edited = api(app, 'PATCH', '/api/v1/tasks/%d' % n, team['token']['dev'], {'title': 'fix'})
    assert edited.status_code == 200 and edited.get_json()['task']['title'] == 'Fix' and edited.get_json()['warnings']
    chatter = api(app, 'PATCH', '/api/v1/tasks/%d' % n, team['token']['dev'], {'title': "I'm on it"})
    assert chatter.status_code == 400
