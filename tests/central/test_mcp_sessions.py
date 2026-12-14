"""Central service: live sessions (central task T-58, design 1, slice 1; MCP only). `initialize` issues an
`Mcp-Session-Id`, each later request updates the session's row, and the state (needs you, finished, working, idle,
stale) is read from central's own data on My work, Admin > Live sessions and the MCP tool `my_sessions`. All through
`POST /mcp`."""
import datetime
import json

from central import mcp_sessions, tasks

from .test_access import new_client, signed_in
from .test_mcp import acct, ok, refused, rpc, token
from .test_mcp_setup import set_up
from .test_repo_url import REPO, conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

H = mcp_sessions.HEADER
POLICY = json.dumps({'base': 'main', 'restricted_paths': ['.env']})
PLAN = ('## Intent\nExport the list as CSV.\n\n## Invariants and failure\nNo backend change.\n\n'
        '## Design and states\nNo UI change.\n\n## Reuse check\nThe csv module of the standard library.\n\n'
        '## Needs a person\nNone.\n')
ITEMS = ('- [ ] **A1 Export.** Add the CSV route in app/export.py.\n'
         '  *Acceptance:* tests in tests/test_export.py pass.\n  *Slice:* 1 Users export the list\n')


def ready(conn, team):
    """alpha's repository is set up, so the work tools run (test_mcp_setup.py)."""
    set_up(conn, team['alpha'])


def connect(app, raw, client='claude-code', version='2.1.0'):
    resp = rpc(app, raw, 'initialize', {'protocolVersion': '2025-06-18', 'clientInfo': {'name': client, 'version': version},
                                        'capabilities': {}})
    assert resp.status_code == 200
    return resp.headers.get(H)


def call(app, raw, sid, tool_name, **arguments):
    resp = rpc(app, raw, 'tools/call', {'name': tool_name, 'arguments': arguments}, headers={H: sid} if sid else None)
    result = resp.get_json()['result']
    assert not result['isError'], result
    return json.loads(result['content'][0]['text'])


def mine(app, raw, **kw):
    return ok(app, raw, 'my_sessions', **kw)['sessions']


def new_task(conn, team, who='dev'):
    a = acct(conn, who)
    return tasks.create(conn, team['alpha'], a, a, 'CSV export', 'Users need it.', START)['number']


# ---------- the session id ----------

def test_initialize_issues_a_session_and_later_calls_update_it(team, conn, app, clock):
    raw = token(conn, 'dev')
    sid = connect(app, raw)
    assert sid and len(sid) >= 32
    row = conn.query_one('SELECT * FROM mcp_session WHERE id = ?', (sid,))
    assert row['client_name'] == 'claude-code' and row['client_version'] == '2.1.0' and row['calls'] == 0
    assert row['account_id'] == acct(conn, 'dev')['id']
    clock.now = START + datetime.timedelta(minutes=5)
    call(app, raw, sid, 'list_projects')
    row = conn.query_one('SELECT * FROM mcp_session WHERE id = ?', (sid,))
    assert row['calls'] == 1 and row['last_tool'] == 'list_projects' and row['last_at'] > row['started_at']


def test_a_header_of_another_token_or_unknown_is_ignored(team, conn, app):
    sid = connect(app, token(conn, 'dev'))
    other = token(conn, 'owner')
    assert rpc(app, other, 'tools/list', headers={H: sid}).status_code == 200      # never 404: still stateless
    assert rpc(app, other, 'tools/list', headers={H: 'nope'}).status_code == 200
    assert conn.query_one('SELECT calls FROM mcp_session WHERE id = ?', (sid,))['calls'] == 0


def test_delete_ends_the_session(team, conn, app):
    raw = token(conn, 'dev')
    sid = connect(app, raw)
    c = new_client(app)
    assert c.delete('/mcp', headers={H: sid, 'Authorization': 'Bearer ' + token(conn, 'owner')}).status_code == 404
    assert c.delete('/mcp', headers={H: sid}).status_code == 401
    assert c.delete('/mcp', headers={H: sid, 'Authorization': 'Bearer ' + raw}).status_code == 204
    assert conn.query_one('SELECT ended_at FROM mcp_session WHERE id = ?', (sid,))['ended_at']
    assert c.delete('/mcp', headers={H: sid, 'Authorization': 'Bearer ' + raw}).status_code == 404
    assert mine(app, raw) == []                                                  # an ended idle session is stale


def test_before_init_db_nothing_is_tracked(team, conn, app):
    conn.execute('DROP TABLE mcp_session')
    conn.commit()
    raw = token(conn, 'dev')
    resp = rpc(app, raw, 'initialize', {'protocolVersion': '2025-06-18'})
    assert resp.status_code == 200 and H not in resp.headers
    assert rpc(app, raw, 'tools/list', headers={H: 'x'}).status_code == 200
    assert 'init-db' in refused(app, raw, 'my_sessions')
    assert signed_in(app, 'owner@example.com').get('/my').status_code == 200


# ---------- the state ----------

def test_working_then_needs_you_then_finished(team, conn, app, clock):
    ready(conn, team)
    n = new_task(conn, team)
    raw = token(conn, 'dev')
    sid = connect(app, raw)
    assert [s['state'] for s in mine(app, raw)] == ['idle']
    claim = call(app, raw, sid, 'claim_next', repo_url=REPO, session='laptop')['claim']
    s = mine(app, raw)[0]
    assert s['state'] == 'working' and s['task']['number'] == n and s['project'] == 'alpha' and s['last_tool'] == 'claim_next'
    call(app, raw, sid, 'post_plan', project='alpha', number=n, claim=claim, plan=PLAN, items=ITEMS,
         autonomy='manual')                                                  # manual: a person decides
    assert mine(app, raw)[0]['state'] == 'needs_you'
    clock.now = START + datetime.timedelta(hours=3)                              # quiet, but still waiting for a person
    assert mine(app, raw)[0]['state'] == 'needs_you'


def test_finished_with_a_pull_request_not_merged(team, conn, app, clock):
    ready(conn, team)
    n = new_task(conn, team)
    raw = token(conn, 'dev')
    sid = connect(app, raw)
    claim = call(app, raw, sid, 'claim_next', repo_url=REPO, session='laptop')['claim']
    call(app, raw, sid, 'post_plan', project='alpha', number=n, claim=claim, plan=PLAN, items=ITEMS, policy=POLICY)
    assert mine(app, raw)[0]['state'] == 'working'                               # approved by the gate: building
    call(app, raw, sid, 'finish_task', project='alpha', number=n, claim=claim, result='done',
         pr_url='https://github.com/example/alpha/pull/9', tests={'command': 'pytest', 'passed': True, 'summary': 'ok'},
         review={'reviewer': 'opus', 'findings': []})
    s = mine(app, raw)[0]
    assert s['state'] == 'finished' and s['task']['pr_url'].endswith('/pull/9')


def test_quiet_sessions_go_stale_and_are_hidden(team, conn, app, clock):
    raw = token(conn, 'dev')
    connect(app, raw)
    clock.now = START + datetime.timedelta(minutes=31)
    assert mine(app, raw) == []
    stale = mine(app, raw, include_stale=True)
    assert [s['state'] for s in stale] == ['stale']


def test_sorted_needs_you_first_and_only_the_persons_own(team, conn, app):
    ready(conn, team)
    raw = token(conn, 'dev')
    connect(app, raw, client='idle one')
    n = new_task(conn, team)
    sid = connect(app, raw, client='planner')
    claim = call(app, raw, sid, 'claim_next', repo_url=REPO, session='x')['claim']
    call(app, raw, sid, 'post_plan', project='alpha', number=n, claim=claim, plan=PLAN, items=ITEMS, autonomy='manual')
    out = call(app, raw, sid, 'my_sessions')['sessions']
    assert [s['state'] for s in out] == ['needs_you', 'idle'] and out[0].get('this') is True and 'id' not in out[0]
    owner = token(conn, 'owner')
    assert mine(app, owner) == []
    assert 'only site admins' in refused(app, owner, 'my_sessions', everyone=True)
    assert len(mine(app, token(conn, 'admin'), everyone=True)) == 2


# ---------- the pages ----------

def test_my_work_shows_the_persons_own_lane(team, conn, app):
    raw = token(conn, 'owner')
    connect(app, raw, client='my laptop')
    page = signed_in(app, 'owner@example.com').get('/my').get_data(as_text=True)
    assert 'Live sessions' in page and 'my laptop' in page and 'data-session-state="idle"' in page
    other = signed_in(app, 'manager@example.com').get('/my').get_data(as_text=True)
    assert 'data-live-sessions' not in other


def test_admin_page_lists_everyone_and_is_for_admins_only(team, conn, app):
    connect(app, token(conn, 'dev'), client='dev laptop')
    page = signed_in(app, 'admin@example.com').get('/admin/sessions')
    assert page.status_code == 200 and 'dev laptop' in page.get_data(as_text=True)
    assert signed_in(app, 'owner@example.com').get('/admin/sessions').status_code == 404
