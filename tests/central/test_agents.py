"""Agent accounts (MCP pivot, phase 4): an account for a Claude that works on its own. It has no password and never
signs in; an admin makes it (with a responsible owner) and its MCP tokens; an owner adds it to a project as a viewer
or developer; a manager gives it tasks. It works only on tasks given to it, never approves plans and gets no
notifications."""
import pytest

from central import accounts, audit, auth, invites, mcp, notifications, projects, tasks

from .test_access import post
from .test_mcp import acct, ok, refused, token
from .test_mcp_setup import set_up
from .test_repo_url import AT, conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)


def agent(conn, handle='builder-1', role='developer', owner='owner'):
    a = accounts.create_agent(conn, handle, 'Builder One', acct(conn, owner), AT)
    alpha = projects.get_by_slug(conn, 'alpha')
    if role:
        projects.add_member(conn, alpha['id'], a['email'], role, AT)
    return a


def agent_token(conn, a, access='full'):
    return mcp.create_token(conn, a, 'hosted', access, 30, START)[0]


# ---------- the account ----------

def test_an_agent_has_a_handle_email_an_owner_and_no_password(team, conn):
    a = agent(conn)
    assert a['email'] == 'builder-1@agents.invalid' and a['role'] == accounts.AGENT and a['name'] == 'Builder One'
    assert a['owner_id'] == acct(conn, 'owner')['id'] and not invites.has_password(a)
    assert [r['owner_email'] for r in accounts.agents(conn)] == ['owner@example.com']
    for bad in ('', 'a b', 'x_y', '-a', 'a' * 33):
        with pytest.raises(accounts.AccountError):
            accounts.create_agent(conn, bad, None, acct(conn, 'owner'))
    with pytest.raises(accounts.AccountError, match='already exists'):
        accounts.create_agent(conn, 'builder-1', None, acct(conn, 'owner'))
    with pytest.raises(accounts.AccountError, match='owner'):
        accounts.create_agent(conn, 'builder-2', None, a)                     # an agent cannot own an agent


def test_an_agent_never_signs_in_and_gets_no_password_or_role_change(team, conn, app):
    a = agent(conn)
    found, reason = auth.authenticate(conn, a['email'], 'anything at all 123', START)
    assert reason == 'agent'
    with pytest.raises(accounts.AccountError):
        accounts.set_password(conn, a['id'], 'violet-anchor-58-tide-long')
    with pytest.raises(accounts.AccountError):
        accounts.set_role(conn, a['id'], 'admin')
    with pytest.raises(invites.InviteError):
        invites.issue(conn, a['id'], 'invite', acct(conn, 'admin')['id'], START)


def test_an_agent_is_a_viewer_or_developer_only(team, conn):
    a = agent(conn, role=None)
    alpha = projects.get_by_slug(conn, 'alpha')
    for role in ('manager', 'owner'):
        with pytest.raises(projects.ProjectError, match='agent'):
            projects.add_member(conn, alpha['id'], a['email'], role, AT)
    projects.add_member(conn, alpha['id'], a['email'], 'developer', AT)
    with pytest.raises(projects.ProjectError, match='agent'):
        projects.set_member_role(conn, alpha['id'], a['id'], 'manager')


# ---------- working on tasks ----------

def test_an_agent_works_only_on_tasks_given_to_it(team, conn, app):
    a = agent(conn)
    manager, alpha = acct(conn, 'manager'), team['alpha']
    tasks.create(conn, alpha, manager, None, 'Pool task', 'For anyone.', START)
    given = tasks.create(conn, alpha, manager, a, 'For the agent', 'Build it.', START)
    set_up(conn, alpha)
    raw = agent_token(conn, a)
    out = ok(app, raw, 'claim_next', project='alpha', session='hosted 1')
    assert out['task']['number'] == given['number'] and out['action'] == 'plan'
    # the agent's own task is held by its first session, and the pool is not for agents: nothing else to take
    assert ok(app, raw, 'claim_next', project='alpha', session='hosted 2')['task'] is None


def test_a_task_given_to_an_agent_stays_out_of_the_pool(team, conn):
    a = agent(conn)
    alpha = team['alpha']
    row = tasks.create(conn, alpha, acct(conn, 'manager'), a, 'For the agent', 'Build it.', START)
    assert tasks.pool_reason(conn, alpha, tasks.get(conn, alpha['id'], row['number']), acct(conn, 'dev'), START) is None


def test_an_agent_never_decides_a_plan_not_even_its_own(team, conn):
    a = agent(conn)
    alpha = team['alpha']
    row = tasks.create(conn, alpha, acct(conn, 'manager'), a, 'For the agent', 'Build it.', START)
    assert tasks.can_decide(conn, alpha, tasks.get(conn, alpha['id'], row['number']), a) is False


def test_an_agent_gets_no_notifications(team, conn):
    a = agent(conn)
    alpha = team['alpha']
    sent = notifications.notify(conn, [a['id'], acct(conn, 'manager')['id']], alpha, 'assigned', 'x', '/x', 'k', START)
    assert sent == [acct(conn, 'manager')['id']]


# ---------- admin page ----------

def test_admins_create_agents_and_make_their_tokens_on_the_agents_page(team, conn):
    admin = team['clients']['admin']
    assert team['clients']['owner'].get('/admin/agents').status_code == 404
    resp = post(admin, '/admin/agents', handle='reviewer', name='Reviewer', owner='manager@example.com')
    assert resp.status_code == 302
    made = accounts.find_by_email(conn, 'reviewer@agents.invalid')
    assert made['role'] == accounts.AGENT and made['owner_id'] == acct(conn, 'manager')['id']
    page = admin.get('/admin/agents').get_data(as_text=True)
    assert 'reviewer@agents.invalid' in page and 'manager@example.com' in page
    bad = post(admin, '/admin/agents', handle='Bad Handle')
    assert bad.status_code == 400
    shown = post(admin, '/admin/agents/%s/token' % made['id'], name='hosted', access='full', days='30')
    body = shown.get_data(as_text=True)
    assert shown.status_code == 200 and 'arm_' in body and 'Reviewer' in body and '/admin/agents' in body
    assert shown.headers['Cache-Control'] == 'no-store'
    assert audit.rows(conn, 'agent.token.create')[-1]['detail']['email'] == 'reviewer@agents.invalid'
    person = acct(conn, 'viewer')
    assert post(admin, '/admin/agents/%s/token' % person['id'], name='x', access='full', days='30').status_code == 404


def test_revoking_an_accounts_tokens_also_revokes_its_mcp_tokens(team, conn):
    a = agent(conn)
    agent_token(conn, a)
    resp = post(team['clients']['admin'], '/admin/accounts/%s/tokens/revoke' % a['id'], confirm='1')
    assert resp.status_code in (200, 302)
    assert all(t['revoked_at'] for t in mcp.tokens_of(conn, a['id']))


def test_no_reset_link_for_an_agent(team, conn):
    a = agent(conn)
    resp = post(team['clients']['admin'], '/admin/accounts/%s/password' % a['id'])
    assert resp.status_code == 400 and 'no password' in resp.get_data(as_text=True)


# ---------- MCP tools ----------

def test_site_admins_create_and_list_agents_through_mcp(team, conn, app):
    admin = token(conn, 'admin')
    out = ok(app, admin, 'create_agent', handle='tester', name='Tester', owner_email='owner@example.com')
    assert out['email'] == 'tester@agents.invalid' and out['owner'] == 'owner@example.com'
    listed = ok(app, admin, 'list_agents')
    assert listed['total'] == 1 and listed['agents'][0]['active_tokens'] == 0
    assert 'site admins' in refused(app, token(conn, 'owner'), 'create_agent', handle='nope')
    assert 'no password' in refused(app, admin, 'account_link', email='tester@agents.invalid')
    assert {'create_agent', 'list_agents'} <= set(mcp.TOOLSETS['site_admin'])


def test_a_manager_gives_a_task_to_an_agent_but_a_developer_cannot(team, conn):
    a = agent(conn)
    alpha = team['alpha']
    assert tasks.create(conn, alpha, acct(conn, 'manager'), a, 'Given', 'x', START)['assignee_id'] == a['id']
    with pytest.raises(tasks.TaskError, match='only a Project Manager, Delivery Manager or admin'):
        tasks.create(conn, alpha, acct(conn, 'dev'), a, 'Not mine to give', 'x', START)
    with pytest.raises(tasks.TaskError, match='only a Project Manager, Delivery Manager or admin'):
        tasks.create(conn, alpha, acct(conn, 'manager'), acct(conn, 'dev'), 'For a person', 'x', START)
