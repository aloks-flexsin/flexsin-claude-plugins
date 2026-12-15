"""Central service: admin-created personal accounts (decision record 0016, section 3). Only a site admin makes one (page and
MCP tool); the person has no password until they use a one-time link; their personal workspace has them as its only member;
nobody can be added to it, they cannot add anyone, and they see nothing of any other workspace."""
import datetime
import json
import re

import pytest

from central import accounts, audit, invites, mcp, projects, workspaces

from .test_access import PW, new_client, post, signed_in
from .test_mcp import call, ok, refused
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START

AT = '2026-11-02T09:00:00Z'
LINK = re.compile(r'readonly value="(?:https?://[^/"]+)?(/invite/[A-Za-z0-9_-]+)"')
NEW_PW = 'cobalt-meadow-91-lantern'


@pytest.fixture(autouse=True)
def clock(app):
    app.config['CLOCK'] = lambda: START


def personal_account(world, email='Solo@Example.com', name='Sol Oh'):
    resp = post(world['clients']['admin'], '/admin/accounts/personal', email=email, name=name)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    return resp


def link_in(resp):
    m = LINK.search(resp.get_data(as_text=True))
    assert m, 'no one-time link on the page'
    return m.group(1)


def accept(app, path):
    c = new_client(app)
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', c.get('/signin').get_data(as_text=True)).group(1)
    resp = c.post(path, data={'password': NEW_PW, 'password_again': NEW_PW, 'csrf_token': csrf})
    assert resp.status_code == 302, resp.get_data(as_text=True)
    return c


def test_a_site_admin_makes_a_personal_account_with_one_link_and_a_workspace_of_its_own(app, world, conn):
    resp = personal_account(world)
    path = link_in(resp)
    solo = accounts.find_by_email(conn, 'solo@example.com')
    assert solo['password_hash'] == invites.NO_PASSWORD and solo['role'] == 'user' and solo['name'] == 'Sol Oh'
    held = workspaces.memberships(conn, solo['id'])
    assert len(held) == 1 and workspaces.DEFAULT_ID not in held                      # not in the default workspace
    [(workspace_id, role)] = held.items()
    ws = workspaces.get(conn, workspace_id)
    assert role == 'owner' and ws['kind'] == 'personal' and ws['created_by'] == world['accounts']['admin']['id']
    assert [m['email'] for m in workspaces.members(conn, workspace_id)] == ['solo@example.com']

    assert audit.rows(conn, 'account.create')[-1]['detail']['kind'] == 'personal'
    assert audit.rows(conn, 'workspace.create')[-1]['detail']['kind'] == 'personal'
    assert audit.rows(conn, 'invite.create')
    token = path.rsplit('/', 1)[1]
    assert token not in str(audit.rows(conn))                                        # the link is never audited ...
    assert token not in repr(conn.query('SELECT * FROM invite'))                     # ... nor stored (only its hash)
    again = world['clients']['admin'].get('/admin/accounts').get_data(as_text=True)
    assert token not in again                                                        # ... and shown once
    assert 'Solo@Example.com'.lower() in again

    c = accept(app, path)                                                            # the person sets a password and is in
    assert c.get('/projects').status_code == 200
    assert new_client(app).get(path).status_code == 404                              # the link is used up
    assert [w['kind'] for w in workspaces.workspaces_of(conn, accounts.find_by_email(conn, 'solo@example.com'))] == ['personal']


def test_a_non_admin_cannot_make_a_personal_account(app, world, conn):
    for who in ('owner', 'manager', 'viewer'):
        assert post(world['clients'][who], '/admin/accounts/personal', email='x@example.com', name='X').status_code == 404
    assert accounts.find_by_email(conn, 'x@example.com') is None
    assert post(new_client(app), '/admin/accounts/personal', email='x@example.com').status_code in (302, 400, 401, 403, 404)
    assert accounts.find_by_email(conn, 'x@example.com') is None
    assert not audit.rows(conn, 'workspace.create')


def test_a_workspace_admin_cannot_make_one_either(app, world, conn):
    workspaces.create(conn, 'Acme', 'acme', 'team', None, AT)
    boss = accounts.create(conn, 'wsadmin@example.com', PW, join_default=False)
    workspaces.add_member(conn, workspaces.get_by_slug(conn, 'acme')['id'], boss, 'owner', AT)
    c = signed_in(app, 'wsadmin@example.com')
    assert post(c, '/admin/accounts/personal', email='x@example.com', name='X').status_code == 404
    assert accounts.find_by_email(conn, 'x@example.com') is None


def test_the_personal_form_refuses_a_bad_or_taken_email_and_keeps_nothing(app, world, conn):
    admin = world['clients']['admin']
    bad = post(admin, '/admin/accounts/personal', email='not-an-email', name='X')
    assert bad.status_code == 400
    taken = post(admin, '/admin/accounts/personal', email='OWNER@example.com', name='X')
    assert taken.status_code == 400 and 'already exists' in taken.get_data(as_text=True)
    assert conn.query_one("SELECT COUNT(*) AS n FROM workspace WHERE kind = 'personal'")['n'] == 0
    assert 'invite/' not in taken.get_data(as_text=True)


def test_the_name_is_optional_and_two_people_with_one_name_get_two_workspaces(app, world, conn):
    personal_account(world, email='one@example.com', name='')
    personal_account(world, email='two@example.com', name='Same Name')
    personal_account(world, email='three@example.com', name='Same Name')
    slugs = [r['slug'] for r in conn.query("SELECT slug FROM workspace WHERE kind = 'personal' ORDER BY slug")]
    assert len(slugs) == 3 and len(set(slugs)) == 3 and all(s.startswith('personal-') for s in slugs)


def test_nobody_can_join_a_personal_workspace_and_its_owner_cannot_add_anyone(app, world, conn):
    personal_account(world)
    solo = accounts.find_by_email(conn, 'solo@example.com')
    [(workspace_id, _)] = workspaces.memberships(conn, solo['id']).items()
    ws = workspaces.get(conn, workspace_id)
    other = world['accounts']['viewer']
    with pytest.raises(workspaces.WorkspaceError, match='personal'):
        workspaces.add_member(conn, workspace_id, other, 'member', AT)
    with pytest.raises(workspaces.WorkspaceError, match='personal'):
        workspaces.ensure_member(conn, workspace_id, other, AT)
    with pytest.raises(workspaces.WorkspaceError, match='personal'):
        workspaces.remove_member(conn, workspace_id, solo['id'])                    # the owner cannot leave either
    with pytest.raises(workspaces.WorkspaceError):
        workspaces.set_member_role(conn, workspace_id, solo['id'], 'member')        # last owner
    assert [m['email'] for m in workspaces.members(conn, workspace_id)] == ['solo@example.com']

    # through the page: the owner reaches their workspace page, and every way to add someone is refused
    link = link_in(post(world['clients']['admin'], '/admin/accounts/personal', email='solo2@example.com', name='Two'))
    c2 = accept(app, link)
    solo2 = accounts.find_by_email(conn, 'solo2@example.com')
    [(ws2_id, _)] = workspaces.memberships(conn, solo2['id']).items()
    slug2 = workspaces.get(conn, ws2_id)['slug']
    assert c2.get('/workspaces/%s' % slug2).status_code == 200
    resp = post(c2, '/workspaces/%s/members' % slug2, email='viewer@example.com', role='member')
    assert resp.status_code == 400 and 'personal' in resp.get_data(as_text=True)
    assert post(c2, '/workspaces/%s/members' % slug2, email='brand-new@example.com', role='member').status_code == 400
    assert accounts.find_by_email(conn, 'brand-new@example.com') is None
    assert [m['email'] for m in workspaces.members(conn, ws2_id)] == ['solo2@example.com']
    assert audit.rows(conn, 'workspace.member.add.refused')
    assert post(c2, '/workspaces/%s/members/%s/remove' % (slug2, solo2['id']), confirm='1').status_code == 400
    assert c2.get('/workspaces/%s' % ws['slug']).status_code == 404                  # and not the other person's workspace
    assert c2.get('/workspaces/default').status_code == 404
    assert c2.get('/admin/workspaces').status_code == 404


def test_a_project_of_a_personal_workspace_takes_no_other_member(app, world, conn):
    personal_account(world)
    solo = accounts.find_by_email(conn, 'solo@example.com')
    [(workspace_id, _)] = workspaces.memberships(conn, solo['id']).items()
    mine = projects.create(conn, 'solo-app', 'Solo app', AT, 'https://github.com/example/solo-app.git', workspace_id=workspace_id)
    projects.add_member(conn, mine['id'], 'solo@example.com', 'owner', AT)
    with pytest.raises(projects.ProjectError):
        projects.add_member(conn, mine['id'], 'viewer@example.com', 'developer', AT)
    with pytest.raises(projects.ProjectError):
        projects.check_open_to_members(conn, mine['id'], 'brand-new@example.com')     # not even by invitation
    assert [m['email'] for m in projects.members(conn, mine['id'])] == ['solo@example.com']
    assert conn.query_one("SELECT COUNT(*) AS n FROM workspace_member WHERE workspace_id = ?", (workspace_id,))['n'] == 1


def test_a_personal_account_sees_nothing_of_the_other_workspaces(app, world, conn):
    link = link_in(personal_account(world))
    c = accept(app, link)
    page = c.get('/projects').get_data(as_text=True)
    assert 'Alpha' not in page
    assert c.get('/projects/alpha/tasks').status_code == 404
    assert c.get('/admin/accounts').status_code == 404
    solo = accounts.find_by_email(conn, 'solo@example.com')
    assert projects.visible_to(conn, solo) == []
    assert workspaces.is_member(conn, workspaces.DEFAULT_ID, solo['id']) is False


# ---------- the MCP tool ----------

def mcp_token(conn, who):
    return mcp.create_token(conn, accounts.find_by_email(conn, '%s@example.com' % who), 'Claude', 'full', 90, START)[0]


def test_the_mcp_tool_makes_a_personal_account_for_a_site_admin_only(app, world, conn):
    out = ok(app, mcp_token(conn, 'admin'), 'create_personal_account', email='Mcp.Solo@example.com', name='Mcp Solo')
    assert out['email'] == 'mcp.solo@example.com' and out['workspace']['kind'] == 'personal'
    assert '/invite/' in out['invite']['link'] and out['invite']['kind'] == 'invite'
    solo = accounts.find_by_email(conn, 'mcp.solo@example.com')
    [(workspace_id, role)] = workspaces.memberships(conn, solo['id']).items()
    assert role == 'owner' and workspaces.get(conn, workspace_id)['slug'] == out['workspace']['slug']
    row = audit.rows(conn, 'account.create')[-1]
    assert row['detail']['kind'] == 'personal' and row['detail']['via'] == 'mcp'
    assert out['invite']['link'].rsplit('/', 1)[1] not in str(audit.rows(conn))
    for who in ('owner', 'manager', 'viewer'):
        assert 'only site admins' in refused(app, mcp_token(conn, who), 'create_personal_account', email='nope@example.com')
    assert accounts.find_by_email(conn, 'nope@example.com') is None
    assert 'already exists' in refused(app, mcp_token(conn, 'admin'), 'create_personal_account', email='owner@example.com')
    assert 'create_personal_account' not in [t['name'] for t in _listed(app, mcp_token(conn, 'owner'))]
    assert 'create_personal_account' in [t['name'] for t in _listed(app, mcp_token(conn, 'admin'))]


def _listed(app, raw):
    resp = new_client(app).post('/mcp', data=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}),
                                headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + raw})
    return resp.get_json()['result']['tools']


def test_a_personal_person_gets_their_workspace_from_whoami_and_list_workspaces(app, world, conn):
    ok(app, mcp_token(conn, 'admin'), 'create_personal_account', email='mcp.solo@example.com', name='Mcp Solo')
    solo = accounts.find_by_email(conn, 'mcp.solo@example.com')
    moment = datetime.datetime(2026, 10, 31, 9, 0, tzinfo=datetime.timezone.utc)
    invites.accept(conn, invites.issue(conn, solo['id'], 'invite', solo['id'], moment), NEW_PW, moment)
    raw = mcp_token(conn, 'mcp.solo')
    listed = ok(app, raw, 'list_workspaces')['workspaces']
    assert [(w['kind'], w['can_manage']) for w in listed] == [('personal', True)]
    assert ok(app, raw, 'whoami')['workspaces'] == listed
    assert ok(app, raw, 'list_projects')['projects'] == []
    assert 'no project' in refused(app, raw, 'list_tasks', project='alpha')
