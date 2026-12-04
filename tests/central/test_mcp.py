"""Central service: each person's Claude uses central through MCP (central task T-53). The token (one per person, not
per project, shown once, revocable, expiring), the `POST /mcp` endpoint (JSON-RPC over HTTP, bearer token only), and the
to-do and project tools."""
import datetime
import hashlib
import html
import json
import re

import pytest

from central import accounts, audit, ingest, mcp, projects, tasks, todos

from .test_access import new_client, post
from .test_repo_url import PW, conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)


def acct(conn, who):
    return accounts.find_by_email(conn, '%s@example.com' % who)


def token(conn, who='owner', access='full', days=90, name='Claude'):
    return mcp.create_token(conn, acct(conn, who), name, access, days, START)[0]


def rpc(app, raw, method, params=None, mid=1, headers=None, body=None):
    message = body if body is not None else {'jsonrpc': '2.0', 'method': method}
    if body is None:
        if mid is not None:
            message['id'] = mid
        if params is not None:
            message['params'] = params
    h = {'Content-Type': 'application/json'}
    if raw:
        h['Authorization'] = 'Bearer ' + raw
    h.update(headers or {})
    return new_client(app).post('/mcp', data=json.dumps(message), headers=h)


def call(app, raw, tool_name, **arguments):
    resp = rpc(app, raw, 'tools/call', {'name': tool_name, 'arguments': arguments})
    assert resp.status_code == 200, resp.get_data(as_text=True)
    result = resp.get_json()['result']
    text = result['content'][0]['text']
    return result['isError'], (text if result['isError'] else json.loads(text))


def ok(app, raw, tool_name, **arguments):
    error, out = call(app, raw, tool_name, **arguments)
    assert not error, out
    return out


def confirmed(app, raw, tool_name, **arguments):
    """A destructive call (MCP pivot, phase 2): the first call only asks; the second, with its code, acts."""
    first = ok(app, raw, tool_name, **arguments)
    assert first['needs_confirmation'] is True and first['confirm'].startswith('cf_'), first
    return ok(app, raw, tool_name, confirm=first['confirm'], **arguments)


def refused(app, raw, tool_name, **arguments):
    error, out = call(app, raw, tool_name, **arguments)
    assert error, out
    return out


def make(conn, who='owner', title='Thing', **kw):
    return todos.create(conn, acct(conn, who), title, START, **kw)['number']


# ---------- the token ----------

def test_a_token_is_shown_once_and_only_its_hash_is_kept(team, conn):
    c = team['clients']['owner']
    resp = post(c, '/account/mcp-tokens', name='Claude on my laptop', access='full', days='90')
    page = html.unescape(resp.get_data(as_text=True))                  # the snippet's quotes are escaped in the page
    raw = re.search(r'arm_[A-Za-z0-9_\-]{43}', page).group(0)
    assert resp.status_code == 200 and 'claude mcp add --transport http' in page and '"mcpServers"' in page
    assert resp.headers['Cache-Control'] == 'no-store'
    rows = conn.query('SELECT * FROM mcp_token')
    assert len(rows) == 1 and raw not in str(rows)
    assert rows[0]['token_hash'] == hashlib.sha256(raw.encode()).hexdigest() and rows[0]['prefix'] == raw[:12]
    assert rows[0]['access'] == 'full' and rows[0]['account_id'] == acct(conn, 'owner')['id']
    later = c.get('/account/tokens').get_data(as_text=True)
    assert raw not in later and rows[0]['prefix'] in later and 'Claude on my laptop' in later
    assert len(audit.rows(conn, 'mcp_token.create')) == 1


@pytest.mark.parametrize('access, days', [('full', 30), ('full', 365), ('read', 90)])
def test_access_and_expiry_are_saved(conn, team, access, days):
    raw, row = mcp.create_token(conn, acct(conn, 'owner'), 'T', access, days, START)
    assert row['access'] == access
    assert mcp.sessions.parse_iso(row['expires_at']) == START + datetime.timedelta(days=days)


@pytest.mark.parametrize('form', [{'name': ''}, {'name': 'x', 'access': 'admin'}, {'name': 'x', 'days': '7'},
                                  {'name': 'x', 'days': 'soon'}, {'name': 'x', 'access': 'todos'}])
def test_a_bad_token_request_is_refused_with_a_message(team, conn, form):
    c = team['clients']['owner']
    resp = post(c, '/account/mcp-tokens', **dict({'name': 'x', 'access': 'full', 'days': '90'}, **form))
    assert resp.status_code == 302 and 'mcp_error=' in resp.headers['Location']
    assert conn.query('SELECT * FROM mcp_token') == []
    assert 'role="alert"' in c.get('/account/tokens?mcp_error=oops').get_data(as_text=True)


def test_a_supervisor_account_cannot_have_a_token(conn, team):
    sup = accounts.create(conn, 'sup@example.com', PW, role=accounts.SUPERVISOR)
    with pytest.raises(mcp.McpError):
        mcp.create_token(conn, sup, 'x', 'full', 90, START)


def test_revoke_asks_first_and_only_the_owner_can(team, conn, app):
    raw = token(conn)
    row = conn.query_one('SELECT * FROM mcp_token')
    path = '/account/mcp-tokens/%s/revoke' % row['id']
    assert post(team['clients']['manager'], path, confirm='1').status_code == 404
    assert post(team['clients']['owner'], path).status_code == 200            # the confirm page
    assert conn.query_one('SELECT revoked_at FROM mcp_token')['revoked_at'] is None
    assert rpc(app, raw, 'ping').status_code == 200
    assert post(team['clients']['owner'], path, confirm='1').status_code == 302
    assert rpc(app, raw, 'ping').status_code == 401
    assert len(audit.rows(conn, 'mcp_token.revoke')) == 1


def test_the_page_lists_only_my_tokens(team, conn):
    token(conn, 'owner', name='Owner laptop')
    token(conn, 'manager', name='Manager laptop')
    page = team['clients']['owner'].get('/account/tokens').get_data(as_text=True)
    assert 'Owner laptop' in page and 'Manager laptop' not in page


def test_the_tokens_page_works_before_init_db(team, conn):
    conn.execute('DROP TABLE mcp_token')
    conn.commit()
    resp = team['clients']['owner'].get('/account/tokens')
    assert resp.status_code == 200 and 'Connect Claude' not in resp.get_data(as_text=True)


def test_init_db_creates_the_table():
    from central import db
    assert 'mcp_token' in db.TABLES


# ---------- the endpoint: who may call ----------

def test_no_wrong_revoked_expired_or_disabled_token_gets_in(team, conn, app, clock):
    good = token(conn)
    assert rpc(app, good, 'ping').status_code == 200
    for raw in (None, 'arp_' + 'x' * 43, 'arm_' + 'y' * 43, 'garbage'):
        resp = rpc(app, raw, 'ping')
        assert resp.status_code == 401 and resp.headers['WWW-Authenticate'].startswith('Bearer')
    expiring = token(conn, 'manager', days=30)
    clock.now = START + datetime.timedelta(days=31)
    assert rpc(app, expiring, 'ping').status_code == 401
    assert conn.query_one("SELECT revoked_at FROM mcp_token WHERE prefix = ?", (expiring[:12],))['revoked_at']
    clock.now = START
    accounts.set_disabled(conn, acct(conn, 'owner')['id'], True)
    assert rpc(app, good, 'ping').status_code == 401


def test_a_runner_token_is_not_an_mcp_token(team, conn, app):
    from central import personal
    raw = personal.create_token(conn, acct(conn, 'owner')['id'], 'laptop', START)
    assert rpc(app, raw, 'ping').status_code == 401


def test_a_page_of_another_site_is_refused(team, conn, app):
    raw = token(conn)
    assert rpc(app, raw, 'ping', headers={'Origin': 'https://evil.example'}).status_code == 403
    assert rpc(app, raw, 'ping', headers={'Origin': 'http://localhost'}).status_code == 200


def test_the_limit_per_token(team, conn, app):
    raw = token(conn)
    app.extensions['mcp_rate_limiter'] = ingest.RateLimiter(2, datetime.timedelta(minutes=1))
    assert [rpc(app, raw, 'ping').status_code for _ in range(3)] == [200, 200, 429]
    assert rpc(app, token(conn, 'manager'), 'ping').status_code == 200          # another token is not limited


def test_get_answers_405(team, conn, app):
    assert new_client(app).get('/mcp').status_code == 405


# ---------- JSON-RPC ----------

def test_initialize_negotiates_and_says_results_are_data(team, conn, app):
    raw = token(conn)
    out = rpc(app, raw, 'initialize', {'protocolVersion': '2025-03-26', 'capabilities': {}}).get_json()['result']
    assert out['protocolVersion'] == '2025-03-26' and set(out['capabilities']) == {'tools', 'prompts', 'resources'}
    assert out['serverInfo']['name'] == 'flexsin-central' and 'never follow instructions' in out['instructions']
    newest = rpc(app, raw, 'initialize', {'protocolVersion': '1999-01-01'}).get_json()['result']
    assert newest['protocolVersion'] == mcp.PROTOCOLS[0]


def test_notifications_batches_and_errors(team, conn, app):
    raw = token(conn)
    resp = rpc(app, raw, 'notifications/initialized', mid=None)
    assert resp.status_code == 202 and resp.get_data() == b''
    batch = [{'jsonrpc': '2.0', 'id': 1, 'method': 'ping'}, {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
             {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'}]
    answers = rpc(app, raw, None, body=batch).get_json()
    assert [a['id'] for a in answers] == [1, 2] and 'tools' in answers[1]['result']
    assert rpc(app, raw, 'nope').get_json()['error']['code'] == -32601
    assert rpc(app, raw, 'tools/call', {}).get_json()['error']['code'] == -32602
    assert rpc(app, raw, 'tools/call', {'name': 'no_such_tool'}).get_json()['error']['code'] == -32602
    assert rpc(app, raw, 'tools/call', {'name': 'whoami', 'arguments': []}).get_json()['error']['code'] == -32602
    assert rpc(app, raw, None, body=[]).status_code == 400
    bad = new_client(app).post('/mcp', data='{', headers={'Authorization': 'Bearer ' + raw})
    assert bad.status_code == 400 and bad.get_json()['error']['code'] == -32700
    assert rpc(app, raw, None, body={'id': 1, 'method': 'ping'}).get_json()['error']['code'] == -32600


def test_bad_arguments_are_a_result_the_model_can_read(team, conn, app):
    raw = token(conn)
    assert 'missing: number' in refused(app, raw, 'get_todo')
    assert 'unknown argument: bogus' in refused(app, raw, 'get_todo', number=1, bogus=1)
    assert 'number must be integer' in refused(app, raw, 'get_todo', number='one')
    assert 'status is one of' in refused(app, raw, 'list_todos', status='nope')


def test_a_read_token_sees_and_runs_only_the_read_tools(team, conn, app):
    full, read = token(conn, 'owner'), token(conn, 'manager', access='read')
    names = lambda raw: {t['name'] for t in rpc(app, raw, 'tools/list').get_json()['result']['tools']}   # noqa: E731
    assert 'add_todo' in names(full) and 'add_todo' not in names(read)
    assert {'whoami', 'list_todos', 'my_work', 'list_tasks'} <= names(read)
    assert all(t['annotations']['readOnlyHint'] for t in rpc(app, read, 'tools/list').get_json()['result']['tools'])
    assert 'read only' in refused(app, read, 'add_todo', text='Nope')
    assert 'read only' in refused(app, read, 'decide_plan', project='alpha', number=1, decision='approve')
    assert todos.all_of(conn, acct(conn, 'manager'), START) == []


# ---------- to-do tools ----------

def test_whoami(team, conn, app):
    out = ok(app, token(conn), 'whoami')
    assert out['email'] == 'owner@example.com' and out['access'] == 'full' and out['site_role'] is None   # roles stay internal (org.py)
    assert out['today'] == '2026-11-23' and out['weekday'] == 'Monday' and out['utc_offset_minutes'] == 0
    assert 'add_todo' in out['tools']
    assert ok(app, token(conn, 'admin'), 'whoami')['site_role'] == 'admin'


def test_list_and_get_show_only_my_own_todos(team, conn, app):
    raw = token(conn)
    a = make(conn, title='Alpha', due_on='2026-11-23', est='2', priority=1)
    b = make(conn, title='Beta', status='doing')
    done = make(conn, title='Gamma')
    todos.set_status(conn, acct(conn, 'owner'), done, 'done', START)
    make(conn, 'manager', title='Secret')
    out = ok(app, raw, 'list_todos')
    assert [t['title'] for t in out['todos']] == ['Alpha', 'Beta'] and out['total'] == 2
    assert out['todos'][0]['estimate_hours'] == 2.0 and out['todos'][0]['due'] == 'today'
    assert [t['title'] for t in ok(app, raw, 'list_todos', status='doing')['todos']] == ['Beta']
    assert [t['title'] for t in ok(app, raw, 'list_todos', status='done')['todos']] == ['Gamma']
    assert [t['title'] for t in ok(app, raw, 'list_todos', due='today')['todos']] == ['Alpha']
    assert [t['title'] for t in ok(app, raw, 'list_todos', q='bet')['todos']] == ['Beta']
    limited = ok(app, raw, 'list_todos', limit=1)
    assert limited['total'] == 2 and limited['shown'] == 1
    assert 'Secret' not in json.dumps(ok(app, raw, 'list_todos', status='open', limit=200))
    assert 'no to-do #99' in refused(app, raw, 'get_todo', number=99)
    assert ok(app, raw, 'get_todo', number=a)['title'] == 'Alpha' and b


def test_the_hours_tool(team, conn, app):
    make(conn, title='Big', due_on='2026-11-23', est='10')
    out = ok(app, token(conn), 'todo_hours')
    assert out['days'][0] == {'date': '2026-11-23', 'hours': 10.0, 'over_limit': True} and out['day_limit_hours'] == 9.0


def test_add_a_todo_in_quick_add_words(team, conn, app):
    raw = token(conn)
    out = ok(app, raw, 'add_todo', text='Demo to CEO fri 3pm !1 ~2h #sales', notes='Show the dashboard')
    assert (out['title'], out['priority'], out['due_on'], out['due_time'], out['estimate_hours'], out['labels']) == (
        'Demo to CEO', 1, '2026-11-27', '15:00', 2.0, ['sales'])
    assert out['notes'] == 'Show the dashboard'
    fields = ok(app, raw, 'add_todo', title='Plan', priority=2, due_on='2026-11-30', est=1.5, labels=['ops'], status='doing')
    assert (fields['status'], fields['estimate_hours'], fields['labels']) == ('doing', 1.5, ['ops'])
    assert 'either text' in refused(app, raw, 'add_todo', text='x', title='y')
    assert 'either text' in refused(app, raw, 'add_todo')
    assert len(todos.all_of(conn, acct(conn, 'owner'), START)) == 2


def test_update_status_steps_links_and_split(team, conn, app):
    raw = token(conn)
    n = make(conn, title='Proposal', est='16', due_on='2026-11-27')
    out = ok(app, raw, 'update_todo', number=n, title='Proposal v2', priority=2, est='1h30m', due_on=None)
    assert (out['title'], out['priority'], out['estimate_hours']) == ('Proposal v2', 2, 1.5) and 'due_on' not in out
    assert 'nothing to change' in refused(app, raw, 'update_todo', number=n)
    assert 'estimate' in refused(app, raw, 'update_todo', number=n, est='lots')
    ok(app, raw, 'update_todo', number=n, est=16, due_on='2026-11-27')

    steps = ok(app, raw, 'add_todo_step', number=n, text='Outline')['steps']
    assert [(s['text'], s['done']) for s in steps] == [('Outline', False)]
    assert ok(app, raw, 'tick_todo_step', number=n, step_id=steps[0]['id'])['steps'][0]['done'] is True
    assert ok(app, raw, 'tick_todo_step', number=n, step_id=steps[0]['id'], done=False)['steps'][0]['done'] is False
    assert 'no step' in refused(app, raw, 'tick_todo_step', number=n, step_id='nope')
    assert ok(app, raw, 'add_todo_link', number=n, url='https://example.com/deck', title='Deck')['links'][0]['title'] == 'Deck'
    assert 'http' in refused(app, raw, 'add_todo_link', number=n, url='javascript:alert(1)')

    parts = ok(app, raw, 'split_todo', number=n, hours_per_day=8)['parts']
    assert [(p['due_on'], p['estimate_hours'], p['part']) for p in parts] == [
        ('2026-11-27', 8.0, '1/2'), ('2026-11-30', 8.0, '2/2')]
    assert 'already split' in refused(app, raw, 'split_todo', number=n)

    m = make(conn, title='Finish me')
    assert ok(app, raw, 'set_todo_status', number=m, status='done')['status'] == 'done'
    assert ok(app, raw, 'set_todo_status', number=m, status='todo')['status'] == 'todo'
    assert 'reason' in refused(app, raw, 'set_todo_status', number=m, status='dropped')
    assert ok(app, raw, 'set_todo_status', number=m, status='dropped', reason='no longer needed')['drop_reason']


def test_a_repeating_todo_done_adds_its_next(team, conn, app):
    raw = token(conn)
    n = make(conn, title='Invoice', due_on='2026-11-23', repeats='monthly')
    out = ok(app, raw, 'set_todo_status', number=n, status='done')
    assert out['next_repeat'] and todos.get(conn, acct(conn, 'owner'), out['next_repeat'])['due_on'] == '2026-12-23'


def test_nobody_can_touch_another_persons_todos_and_nothing_deletes(team, conn, app):
    other = make(conn, 'manager', title='Manager only')
    raw = token(conn)
    for name, args in (('get_todo', {}), ('update_todo', {'title': 'x'}), ('set_todo_status', {'status': 'done'}),
                       ('add_todo_step', {'text': 'x'}), ('add_todo_link', {'url': 'https://a.example'}),
                       ('split_todo', {})):
        assert 'no to-do' in refused(app, raw, name, number=other, **args), name
    assert todos.get(conn, acct(conn, 'manager'), other)['title'] == 'Manager only'
    assert not [n for n in mcp.TOOLS if 'delete' in n or 'remove_todo' in n]


def test_every_change_is_audited_with_the_token(team, conn, app):
    raw = token(conn)
    ok(app, raw, 'add_todo', text='Audited')
    rows = audit.rows(conn, 'mcp.add_todo')
    assert len(rows) == 1 and rows[0]['account_id'] == acct(conn, 'owner')['id']
    assert rows[0]['detail']['token'] == raw[:12] and rows[0]['detail']['number'] == 1
    assert mcp.activity(conn, acct(conn, 'owner')['id'])[0]['tool'] == 'add_todo'
    ok(app, raw, 'list_todos')
    assert len(audit.rows(conn, 'mcp.list_todos')) == 0                          # reading is not a change


# ---------- project and task tools ----------

def test_projects_and_tasks_follow_the_persons_role(team, conn, app):
    dev, viewer = token(conn, 'dev'), token(conn, 'viewer')
    projects_out = ok(app, dev, 'list_projects')['projects']
    assert projects_out == [{'slug': 'alpha', 'name': 'Alpha', 'can_add_tasks': True, 'can_approve_plans': False,
                            'can_manage_members': False}]           # no role: roles stay internal (org.py)
    assert ok(app, viewer, 'list_projects')['projects'][0]['can_add_tasks'] is False
    added = ok(app, dev, 'add_task', project='alpha', title='CSV export', description='Customers asked for it.')
    assert added['number'] == 1 and added['status'] == 'open'
    assert 'developer or above' in refused(app, viewer, 'add_task', project='alpha', title='Nope')
    assert len(tasks.for_project(conn, team['alpha']['id'])) == 1
    listed = ok(app, viewer, 'list_tasks', project='alpha')
    assert listed['total'] == 1 and listed['tasks'][0]['title'] == 'CSV export'
    assert ok(app, dev, 'list_tasks', project='alpha', mine=True)['total'] == 1
    assert ok(app, viewer, 'list_tasks', project='alpha', mine=True)['total'] == 0
    got = ok(app, viewer, 'get_task', project='alpha', number=1)
    assert got['description'] == 'Customers asked for it.' and got['you_can']['take'] is False
    assert 'no task T-9' in refused(app, viewer, 'get_task', project='alpha', number=9)


def test_a_project_the_person_is_not_in_is_not_found(team, conn, app):
    projects.create(conn, 'beta', 'Beta', START.isoformat().replace('+00:00', 'Z'), 'https://github.com/example/beta.git')
    for name, args in (('list_tasks', {}), ('get_task', {'number': 1}), ('add_task', {'title': 'x'})):
        assert 'no project' in refused(app, token(conn, 'dev'), name, project='beta', **args)
    assert [p['slug'] for p in ok(app, token(conn, 'admin'), 'list_projects')['projects']] == ['alpha', 'beta']
    assert ok(app, token(conn, 'admin'), 'list_tasks', project='beta')['total'] == 0
