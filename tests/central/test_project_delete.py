"""Central service: a site admin deletes a project for every member (projects.delete, POST /projects/<slug>/delete)."""
import datetime

from central import accounts, attachments, audit, notifications, projects, tasks, todos, tokens

from .test_access import post
from .test_confirm import asks
from .test_repo_url import AT, conn, world  # noqa: F401  (fixtures)

NOW = datetime.datetime(2026, 12, 7, 9, 0, tzinfo=datetime.timezone.utc)
URL = '/projects/alpha/delete'


def project_tables(conn):
    """Every table whose `project_id` must go with the project, read from the database so a new table is covered."""
    out = []
    for t in conn.query("SELECT name FROM sqlite_master WHERE type = 'table'"):
        for fk in conn.query('PRAGMA foreign_key_list(%s)' % t['name']):
            if fk['table'] == 'project':
                out.append((t['name'], fk['from'], fk['on_delete']))
    return out


def fill(conn, world):
    owner = accounts.find_by_email(conn, 'owner@example.com')
    t = tasks.create(conn, world['alpha'], owner, owner, 'CSV export', '', NOW)
    attachments.add(conn, world['alpha'], t['number'], owner, 'a.png', b'\x89PNG\r\n\x1a\nxx', NOW)
    tokens.create(conn, world['alpha']['id'], ['pull'], owner['id'], AT)
    notifications.notify(conn, [owner['id']], world['alpha'], 'assigned', 'x', '/x', 'k', NOW)
    todo = todos.create(conn, owner, 'Mine', NOW)
    conn.execute('UPDATE todo SET project_id = ?, project_name = ?, task_number = 1 WHERE id = ?',
                 (world['alpha']['id'], 'Alpha', todo['id']))
    conn.execute("INSERT INTO friction_signature (signature, kind, subject, state, task_project_id, task_number)"
                 " VALUES ('s', 'k', 'x', 'drafted', ?, 1)", (world['alpha']['id'],))
    audit.record(conn, 'task.create', AT, account_id=owner['id'], project_id=world['alpha']['id'])
    conn.commit()


def test_an_admin_deletes_a_project_for_everyone(world, conn):
    fill(conn, world)
    beta = projects.create(conn, 'beta', 'Beta', AT, 'https://github.com/example/beta.git')
    projects.add_member(conn, beta['id'], 'owner@example.com', 'owner', AT)
    resp = post(world['clients']['admin'], URL, typed_slug='alpha', confirm='1')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/projects')
    conn.rollback()
    assert projects.get_by_slug(conn, 'alpha') is None
    for table, column, rule in project_tables(conn):
        assert rule in ('CASCADE', 'SET NULL'), table
        assert conn.query('SELECT 1 FROM %s WHERE %s = ?' % (table, column), (world['alpha']['id'],)) == [], table
    for who in ('owner', 'manager', 'viewer', 'admin'):
        assert world['clients'][who].get('/projects/alpha/tasks').status_code == 404
        assert 'Alpha' not in world['clients'][who].get('/projects').get_data(as_text=True)
        assert accounts.find_by_email(conn, '%s@example.com' % who) is not None
    assert projects.member_role(conn, beta['id'], world['accounts']['owner']['id']) == 'owner'      # others untouched
    [row] = audit.rows(conn, 'project.delete')
    assert row['account_id'] == world['accounts']['admin']['id'] and row['project_id'] is None
    assert row['detail']['slug'] == 'alpha' and sorted(row['detail']['members']) == [
        'manager@example.com', 'owner@example.com', 'viewer@example.com']
    assert len(audit.rows(conn, 'task.create')) == 1                                                # history stays
    todo = conn.query_one('SELECT * FROM todo')
    assert (todo['title'], todo['project_id'], todo['task_number']) == ('Mine', None, None)
    assert conn.query_one('SELECT state FROM friction_signature')['state'] == 'watching'


def test_it_asks_first_and_needs_the_slug(world, conn):
    admin = world['clients']['admin']
    for typed in ('', 'Alpha', 'beta'):
        resp = post(admin, URL, typed_slug=typed, confirm='1')
        assert resp.status_code == 400 and 'Type the project' in resp.get_data(as_text=True)
    resp = post(admin, URL, typed_slug='alpha')
    asks(resp, 'Delete Alpha?')
    assert 'name="typed_slug" value="alpha"' in resp.get_data(as_text=True)
    assert projects.get_by_slug(conn, 'alpha') is not None and audit.rows(conn, 'project.delete') == []


def test_only_site_admins_delete(world, conn):
    for who in ('owner', 'manager', 'viewer'):
        assert post(world['clients'][who], URL, typed_slug='alpha', confirm='1').status_code == 404
        assert URL not in world['clients'][who].get('/projects/alpha/settings/repository').get_data(as_text=True)
    assert URL in world['clients']['admin'].get('/projects/alpha/settings/repository').get_data(as_text=True)
    assert projects.get_by_slug(conn, 'alpha') is not None


def test_it_needs_the_csrf_token(world, conn):
    resp = world['clients']['admin'].post(URL, data={'typed_slug': 'alpha', 'confirm': '1'})
    assert resp.status_code in (400, 403) and projects.get_by_slug(conn, 'alpha') is not None


def test_the_repository_can_be_registered_again(world, conn):
    post(world['clients']['admin'], URL, typed_slug='alpha', confirm='1')
    conn.rollback()
    assert projects.create(conn, 'alpha', 'Alpha', AT, world['alpha']['repo_url'])['slug'] == 'alpha'
    assert projects.members(conn, projects.get_by_slug(conn, 'alpha')['id']) == []
