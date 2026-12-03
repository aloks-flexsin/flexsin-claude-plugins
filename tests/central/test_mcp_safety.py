"""Central service: MCP safety and scale (MCP pivot, phase 2). A destructive call needs a second, confirmed call whose
code is stored in the database; a connection may ask for some toolsets only, and finds and runs the rest with
search_tools and run_tool."""
import datetime
import json

from central import accounts, audit, mcp, tasks

from .test_access import new_client
from .test_mcp import acct, confirmed, ok, refused, rpc, token
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)


def new_task(conn, team, who='manager', title='Old idea'):
    a = acct(conn, who)
    return tasks.create(conn, team['alpha'], a, a, title, 'Maybe later.', START)['number']


def status(conn, team, n):
    return tasks.get(conn, team['alpha']['id'], n)['status']


CLOSE = {'as': 'closed', 'reason': 'Not needed'}


# ---------- two-step confirmation ----------

def test_a_destructive_call_only_asks_first(team, conn, app):
    n = new_task(conn, team)
    raw = token(conn, 'manager')
    first = ok(app, raw, 'close_task', project='alpha', number=n, **CLOSE)
    assert first['needs_confirmation'] is True and 'close_task(' in first['summary'] and 'Not needed' in first['summary']
    assert first['expires_in_minutes'] == mcp.CONFIRM_MINUTES and 'nothing was changed' in first['next']
    assert status(conn, team, n) == 'open' and audit.rows(conn, 'task.close') == []
    stored = conn.query_one('SELECT * FROM mcp_confirm')
    assert stored['code_hash'] != first['confirm'] and first['confirm'] not in json.dumps(dict(stored))   # only the hash
    done = ok(app, raw, 'close_task', project='alpha', number=n, confirm=first['confirm'], **CLOSE)
    assert done['status'] == 'closed' and status(conn, team, n) == 'closed'
    assert audit.rows(conn, 'mcp.close_task')[-1]['detail']['confirmed'] == stored['id']
    assert conn.query_one('SELECT used_at FROM mcp_confirm')['used_at']


def test_a_code_works_once_for_the_same_call_and_token_only(team, conn, app, clock):
    a, b = new_task(conn, team), new_task(conn, team, title='Other')
    raw = token(conn, 'manager')
    code = ok(app, raw, 'close_task', project='alpha', number=a, **CLOSE)['confirm']
    assert 'arguments differ' in refused(app, raw, 'close_task', project='alpha', number=b, confirm=code, **CLOSE)
    assert 'not valid' in refused(app, token(conn, 'manager', name='Other'), 'close_task', project='alpha', number=a,
                                  confirm=code, **CLOSE)
    assert 'not valid' in refused(app, raw, 'close_task', project='alpha', number=a, confirm='cf_made_up', **CLOSE)
    assert status(conn, team, a) == 'open' and status(conn, team, b) == 'open'
    ok(app, raw, 'close_task', project='alpha', number=a, confirm=code, **CLOSE)
    assert 'not valid' in refused(app, raw, 'close_task', project='alpha', number=a, confirm=code, **CLOSE)
    later = ok(app, raw, 'close_task', project='alpha', number=b, **CLOSE)['confirm']
    clock.now = START + datetime.timedelta(minutes=mcp.CONFIRM_MINUTES + 1)
    assert 'not valid' in refused(app, raw, 'close_task', project='alpha', number=b, confirm=later, **CLOSE)
    assert status(conn, team, b) == 'open'


def test_no_code_for_a_call_that_would_be_refused(team, conn, app):
    n = new_task(conn, team)
    assert 'closes a task' in refused(app, token(conn, 'viewer'), 'close_task', project='alpha', number=n, **CLOSE)
    assert 'say why' in refused(app, token(conn, 'manager'), 'close_task', project='alpha', number=n, **{'as': 'closed'})
    assert 'only site admins' in refused(app, token(conn, 'owner'), 'set_account_disabled', email='viewer@example.com',
                                         disabled=True)
    assert 'only owners' in refused(app, token(conn, 'manager'), 'remove_member', project='alpha', email='viewer@example.com')
    assert conn.query_one('SELECT COUNT(*) AS n FROM mcp_confirm')['n'] == 0


def test_only_the_destructive_form_asks(team, conn, app):
    admin = token(conn, 'admin')
    assert ok(app, admin, 'set_account_disabled', email='viewer@example.com', disabled=False).get('needs_confirmation') is None
    assert ok(app, admin, 'set_account_disabled', email='viewer@example.com', disabled=True)['needs_confirmation'] is True
    assert accounts.is_enabled(accounts.find_by_email(conn, 'viewer@example.com'))
    assert 'unknown argument' in refused(app, admin, 'list_accounts', confirm='cf_x')       # only destructive tools take it


def test_rejecting_a_plan_needs_confirmation(team, conn, app):
    a = acct(conn, 'owner')
    t = tasks.create(conn, team['alpha'], a, a, 'CSV', 'x', START)
    _, claim = tasks.take_next(conn, team['alpha'], a, 'r', START)
    tasks.post_plan(conn, team['alpha'], t['number'], claim, '## Intent\nx', '- [ ] **E1 x.**', START)
    manager = token(conn, 'manager')
    out = confirmed(app, manager, 'decide_plan', project='alpha', number=t['number'], decision='reject')
    assert out['status'] == 'rejected'


def test_the_list_marks_destructive_tools(team, conn, app):
    tools = {t['name']: t for t in rpc(app, token(conn, 'admin'), 'tools/list').get_json()['result']['tools']}
    for name in mcp.DESTRUCTIVE:
        assert tools[name]['annotations']['destructiveHint'] is True and 'confirm' in tools[name]['inputSchema']['properties']
    assert tools['add_todo']['annotations']['destructiveHint'] is False


def test_every_destructive_change_in_the_audit_was_confirmed(team, conn, app):
    """The phase-2 gate: no destructive write through MCP without a confirmation in the audit."""
    n = new_task(conn, team)
    confirmed(app, token(conn, 'manager'), 'close_task', project='alpha', number=n, **CLOSE)
    confirmed(app, token(conn, 'admin'), 'revoke_account_tokens', email='viewer@example.com')
    rows = [r for r in audit.rows(conn) if r['action'].startswith('mcp.') and r['action'][4:] in mcp.DESTRUCTIVE]
    assert len(rows) == 2 and all(r['detail'].get('confirmed') for r in rows)


# ---------- toolsets and tool search ----------

def listed(app, raw, toolsets=None):
    path = '/mcp' + ('?toolsets=' + toolsets if toolsets is not None else '')
    resp = new_client(app).post(path, data=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}),
                                headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + raw})
    return resp


def names(resp):
    return {t['name'] for t in resp.get_json()['result']['tools']}


def test_a_connection_can_ask_for_some_toolsets(team, conn, app):
    raw = token(conn, 'dev')
    every = names(listed(app, raw))
    work = names(listed(app, raw, 'work'))
    assert {'claim_next', 'finish_task', 'whoami', 'search_tools', 'run_tool'} <= work
    assert 'add_todo' not in work and 'add_todo' in every and len(work) < len(every)
    assert {'add_todo', 'claim_next'} <= names(listed(app, raw, 'work,todos'))
    bad = listed(app, raw, 'work,nope')
    assert bad.status_code == 400 and 'nope' in bad.get_json()['error']


def test_site_tools_are_listed_for_site_admins_only(team, conn, app):
    assert 'create_account' not in names(listed(app, token(conn, 'owner')))
    assert 'create_account' in names(listed(app, token(conn, 'admin')))


def test_every_tool_is_in_a_toolset():
    assert all(mcp.toolsets_of(name) for name in mcp.TOOLS)
    assert all(n in mcp.TOOLS for names_ in mcp.TOOLSETS.values() for n in names_)


def test_search_and_run_a_tool_outside_the_chosen_toolsets(team, conn, app):
    raw = token(conn, 'dev')
    found = ok(app, raw, 'search_tools', query='add todo')['tools']
    assert found[0]['name'] == 'add_todo' and found[0]['changes_something'] is True and 'todos' in found[0]['toolsets']
    assert 'work' in ok(app, raw, 'search_tools')['toolsets']
    made = ok(app, raw, 'run_tool', name='add_todo', arguments={'text': 'Call the bank'})
    assert made['title'] == 'Call the bank'
    assert 'read only' in refused(app, token(conn, 'dev', access='read'), 'run_tool', name='add_todo',
                                  arguments={'text': 'Nope'})
    assert 'unknown tool' in refused(app, raw, 'run_tool', name='nope')
    assert 'run run_tool directly' in refused(app, raw, 'run_tool', name='run_tool', arguments={})


def test_run_tool_keeps_the_confirmation(team, conn, app):
    n = new_task(conn, team)
    raw = token(conn, 'manager')
    args = dict(project='alpha', number=n, **CLOSE)
    first = ok(app, raw, 'run_tool', name='close_task', arguments=args)
    assert first['needs_confirmation'] is True and status(conn, team, n) == 'open'
    ok(app, raw, 'run_tool', name='close_task', arguments=dict(args, confirm=first['confirm']))
    assert status(conn, team, n) == 'closed'


def test_a_read_token_sees_run_tool_as_read_only(team, conn, app):
    read = {t['name']: t for t in rpc(app, token(conn, 'dev', access='read'), 'tools/list').get_json()['result']['tools']}
    full = {t['name']: t for t in rpc(app, token(conn, 'dev'), 'tools/list').get_json()['result']['tools']}
    assert read['run_tool']['annotations']['readOnlyHint'] is True
    assert full['run_tool']['annotations']['readOnlyHint'] is False

