"""Site admins add a to-do to another person's list (todos.add_for): the quick-add "For" choice and MCP add_todo `for`."""
from central import accounts, todos

from .test_access import post
from .test_mcp import acct, ok, refused, token
from .test_repo_url import PW, conn, signed_in, world  # noqa: F401  (fixtures)
from .test_tasks import START, add, api, clock, team  # noqa: F401  (fixtures)


def rows(conn, who):
    conn.rollback()
    return conn.query('SELECT * FROM todo WHERE account_id = ? ORDER BY number', (acct(conn, who)['id'],))


def test_an_admin_adds_a_todo_to_a_members_list(team, conn):
    admin, dev = team['clients']['admin'], acct(conn, 'dev')
    page = admin.get('/todos').get_data(as_text=True)
    assert 'name="for"' in page and dev['id'] in page and acct(conn, 'admin')['id'] not in page.split('name="for"')[1].split('</select>')[0]
    resp = post(admin, '/todos', text='Send the demo fri !1 #sales ~2h', **{'for': dev['id']})
    assert resp.status_code == 302 and 'added_for=' in resp.headers['Location']
    [row] = rows(conn, 'dev')
    assert row['title'] == 'Send the demo' and row['priority'] == 1 and row['est_minutes'] == 120
    assert row['notes'].startswith('Added by ') and rows(conn, 'admin') == []
    assert 'Added to the to-dos of' in admin.get(resp.headers['Location']).get_data(as_text=True)
    assert admin.get('/todos/%d' % row['number']).status_code == 404            # still private
    assert 'Send the demo' in team['clients']['dev'].get('/todos').get_data(as_text=True)
    [seen] = conn.query("SELECT * FROM audit WHERE action = 'todo.add_for'")
    assert seen['account_id'] == acct(conn, 'admin')['id'] and dev['id'] in seen['detail']


def test_only_admins_add_for_someone_else(team, conn):
    owner = team['clients']['owner']
    assert 'name="for"' not in owner.get('/todos').get_data(as_text=True)
    resp = post(owner, '/todos', text='Sneaky', **{'for': acct(conn, 'dev')['id']})
    assert 'error=' in resp.headers['Location'] and rows(conn, 'dev') == [] and rows(conn, 'owner') == []
    post(owner, '/todos', text='Mine', **{'for': acct(conn, 'owner')['id']})      # for oneself: a plain add
    assert [r['title'] for r in rows(conn, 'owner')] == ['Mine']


def test_no_todo_for_a_disabled_person_an_agent_or_nobody(team, conn):
    admin = team['clients']['admin']
    accounts.set_disabled(conn, acct(conn, 'dev')['id'], True)
    assert 'error=' in post(admin, '/todos', text='x', **{'for': acct(conn, 'dev')['id']}).headers['Location']
    assert 'error=' in post(admin, '/todos', text='x', **{'for': 'nobody'}).headers['Location']
    assert rows(conn, 'dev') == [] and rows(conn, 'admin') == []


def test_mcp_add_todo_for(app, team, conn):
    admin = token(conn, 'admin')
    out = ok(app, admin, 'add_todo', text='Call the client tomorrow', notes='About the invoice', **{'for': 'dev@example.com'})
    assert out['for'] == 'dev@example.com' and out['title'] == 'Call the client'
    [row] = rows(conn, 'dev')
    assert row['notes'].startswith('Added by ') and 'About the invoice' in row['notes']
    ok(app, admin, 'add_todo', title='Review', priority=2, **{'for': 'dev@example.com'})
    assert [r['title'] for r in rows(conn, 'dev')] == ['Call the client', 'Review']
    refused(app, token(conn, 'owner'), 'add_todo', title='x', **{'for': 'dev@example.com'})
    refused(app, admin, 'add_todo', title='x', **{'for': 'ghost@example.com'})
    assert len(rows(conn, 'dev')) == 2
