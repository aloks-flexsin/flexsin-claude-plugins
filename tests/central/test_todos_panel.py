"""Central service: editing to-dos on the board (central task T-44). The side panel's content, the status route, and
the JSON every to-do action answers when the board's script sends X-Todo-Panel; without it, the same redirects."""
import datetime
import io
import re

from central import accounts, todos

from .test_access import post
from .test_repo_url import conn, world  # noqa: F401  (fixtures)

NOW = datetime.datetime.now(datetime.timezone.utc)


def me(conn):
    return accounts.find_by_email(conn, 'owner@example.com')


def make(conn, title='Thing', **kw):
    return todos.create(conn, me(conn), title, NOW, **kw)['number']


def token(client):
    return re.search(r'name="csrf_token" value="([^"]+)"', client.get('/todos').get_data(as_text=True)).group(1)


def panel_post(client, path, mode='1', **data):
    data.setdefault('csrf_token', token(client))
    return client.post(path, data=data, headers={'X-Todo-Panel': mode})


def test_the_panel_is_the_todos_content_for_its_owner_only(world, conn):
    n = make(conn, title='Demo to CEO', est='2')
    c = world['clients']['owner']
    resp = c.get('/todos/%d/panel' % n)
    page = resp.get_data(as_text=True)
    assert resp.status_code == 200 and resp.headers['Cache-Control'] == 'no-store'
    assert 'Demo to CEO' in page and 'data-panel-close' in page and 'data-todo-edit' in page and '<html' not in page
    assert world['clients']['manager'].get('/todos/%d/panel' % n).status_code == 404
    assert 'data-panel-close' not in c.get('/todos/%d' % n).get_data(as_text=True)          # the page has no close


def test_a_field_save_answers_the_board_the_hours_and_the_panel(world, conn):
    n = make(conn, title='Old title', due_on=NOW.date().isoformat())
    c = world['clients']['owner']
    resp = panel_post(c, '/todos/%d' % n, mode='fields', title='New title', est='3')
    body = resp.get_json()
    assert resp.status_code == 200 and body['ok'] and body['number'] == n and not body['closed']
    assert 'New title' in body['columns'] and 'data-col="todo"' in body['columns']
    assert 'Today 3 h' in body['load'] and 'New title' in body['panel']
    assert todos.get(conn, me(conn), n)['est_minutes'] == 180


def test_actions_answer_json_and_errors_carry_their_status(world, conn):
    n = make(conn)
    c = world['clients']['owner']
    body = panel_post(c, '/todos/%d/checks' % n, text='Step one').get_json()
    assert 'Step one' in body['panel']
    bad = panel_post(c, '/todos/%d' % n, mode='fields', est='lots')
    assert bad.status_code == 400 and 'estimate' in bad.get_json()['error']
    assert panel_post(world['clients']['manager'], '/todos/%d' % n, title='x').status_code == 404


def test_status_route_moves_the_todo(world, conn):
    n = make(conn)
    c = world['clients']['owner']
    body = panel_post(c, '/todos/%d/status' % n, status='waiting').get_json()
    assert todos.get(conn, me(conn), n)['status'] == 'waiting' and 'todo-card s-waiting' in body['columns']
    assert panel_post(c, '/todos/%d/status' % n, status='dropped').status_code == 400
    assert post(c, '/todos/%d/status' % n, status='doing').status_code == 302                 # the page's form


def test_card_quick_forms_done_and_move(world, conn):
    n = make(conn)
    c = world['clients']['owner']
    body = panel_post(c, '/todos/%d/done' % n, mode='fields').get_json()
    assert todos.get(conn, me(conn), n)['status'] == 'done' and 'todo-card s-done' in body['columns']
    m = make(conn)
    body = panel_post(c, '/todos/%d/move' % m, mode='fields', dir='right').get_json()
    assert todos.get(conn, me(conn), m)['status'] == 'doing' and body['ok']


def test_delete_closes_and_send_goes(world, conn):
    n = make(conn, title='To delete')
    c = world['clients']['owner']
    body = panel_post(c, '/todos/%d/delete' % n, confirm='1').get_json()
    assert body['closed'] and 'panel' not in body and 'To delete' not in body['columns']
    s = make(conn, title='To send')
    body = panel_post(c, '/todos/%d/send' % s, project='alpha').get_json()
    assert body['go'].startswith('/projects/alpha/tasks/')


def test_a_partly_refused_upload_reports_and_keeps_the_rest(world, conn):
    n = make(conn)
    c = world['clients']['owner']
    resp = c.post('/todos/%d/files' % n, headers={'X-Todo-Panel': '1'}, content_type='multipart/form-data',
                  data={'csrf_token': token(c), 'files': [(io.BytesIO(b'%PDF-1.7'), 'a.pdf'), (io.BytesIO(b'GIF89a'), 'b.gif')]})
    body = resp.get_json()
    assert resp.status_code == 200 and not body['ok'] and 'GIF' in body['error'] and 'a.pdf' in body['panel']


def test_without_the_header_every_route_still_redirects(world, conn):
    n = make(conn, est='16')
    c = world['clients']['owner']
    for path, data in (('/todos/%d' % n, {'title': 'T'}), ('/todos/%d/checks' % n, {'text': 'x'}),
                       ('/todos/%d/move' % n, {'dir': 'down'}), ('/todos/%d/status' % n, {'status': 'todo'}),
                       ('/todos/%d/links' % n, {'url': 'https://example.com'}),
                       ('/todos/%d/split' % n, {'per_day': '8'}), ('/todos/%d/done' % n, {})):
        assert post(c, path, **data).status_code == 302, path


def test_the_board_has_the_panel_chips_and_open_links(world, conn):
    n = make(conn, title='Chipped', priority=2, est='1.5')
    page = world['clients']['owner'].get('/todos').get_data(as_text=True)
    assert 'data-todo-panel' in page and 'data-todo-load' in page
    assert 'data-todo-open="%d"' % n in page and 'data-chip="priority" data-value="2"' in page
    assert 'data-chip="est" data-value="1.5"' in page and 'todo-done-form' in page
    assert 'data-todo-open="%d"' % n in world['clients']['owner'].get('/todos?view=list').get_data(as_text=True)
