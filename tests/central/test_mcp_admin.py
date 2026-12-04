"""Central service: MCP tools for administration (central task T-54): a project's members and settings (owners and
admins), site accounts and frictions (site admins), and the person's own name. Each asks for the role the page asks for."""
from central import accounts, audit, mcp, projects

from .test_mcp import acct, confirmed, ok, refused, rpc, token
from .test_repo_url import PW, conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

NEW_REPO = 'https://github.com/example/alpha-renamed.git'


def member_roles(conn, team):
    return {m['email']: m['role'] for m in projects.members(conn, team['alpha']['id'])}


def test_members_are_listed_for_every_member(team, conn, app):
    out = ok(app, token(conn, 'viewer'), 'list_members', project='alpha')
    assert out['can_manage_members'] is False and 'roles' not in out
    assert {m['email'] for m in out['members']} == {'owner@example.com', 'manager@example.com', 'viewer@example.com',
                                                    'dev@example.com'}
    assert all('role' not in m for m in out['members'])                    # roles stay internal (org.py)
    owner = ok(app, token(conn, 'owner'), 'list_members', project='alpha')
    assert owner['can_manage_members'] is True and 'roles' not in owner and all('role' not in m for m in owner['members'])
    admin = ok(app, token(conn, 'admin'), 'list_members', project='alpha')       # only site admins see roles
    assert {(m['email'], m['role']) for m in admin['members']} == {
        ('owner@example.com', 'Project Manager'), ('manager@example.com', 'Manager'), ('viewer@example.com', 'Viewer'),
        ('dev@example.com', 'Developer')}


def test_only_owners_and_admins_manage_members(team, conn, app):
    for who in ('manager', 'dev', 'viewer'):
        assert 'only owners' in refused(app, token(conn, who), 'add_member', project='alpha', email='x@example.com')
        assert 'only site admins' in refused(app, token(conn, who), 'set_member_role', project='alpha',
                                             email='viewer@example.com', role='developer')
        assert 'only owners' in refused(app, token(conn, who), 'remove_member', project='alpha', email='viewer@example.com')
    assert 'viewer@example.com' in member_roles(conn, team)


def test_add_invite_change_and_remove_a_member(team, conn, app):
    owner = token(conn, 'owner')
    out = ok(app, owner, 'add_member', project='alpha', email='Newbie@Example.com', role='developer')
    assert out['new_account'] is True and '/invite/' in out['invite']['link'] and out['invite']['kind'] == 'invite'
    assert member_roles(conn, team)['newbie@example.com'] == 'developer'
    assert audit.rows(conn, 'member.add')[-1]['detail']['via'] == 'mcp'
    assert audit.rows(conn, 'account.create')[-1]['detail']['email'] == 'newbie@example.com'
    again = ok(app, owner, 'reinvite_member', project='alpha', email='newbie@example.com')
    assert again['invite']['link'] != out['invite']['link']
    assert 'already set a password' in refused(app, owner, 'reinvite_member', project='alpha', email='viewer@example.com')
    ok(app, owner, 'cancel_invite', project='alpha', email='newbie@example.com')
    assert 'newbie@example.com' not in member_roles(conn, team)
    assert 'already joined' in refused(app, owner, 'cancel_invite', project='alpha', email='viewer@example.com')

    solo = accounts.create(conn, 'solo@example.com', PW)           # has a password: added without a link
    out = ok(app, owner, 'add_member', project='alpha', email=solo['email'])
    assert out['new_account'] is False and 'invite' not in out and member_roles(conn, team)['solo@example.com'] == 'developer'
    admin = token(conn, 'admin')                                    # roles are changed by site admins only
    assert 'only site admins' in refused(app, owner, 'set_member_role', project='alpha', email='solo@example.com',
                                         role='viewer')
    assert ok(app, admin, 'set_member_role', project='alpha', email='solo@example.com', role='viewer')['role'] == 'viewer'
    assert member_roles(conn, team)['solo@example.com'] == 'viewer'
    assert 'role' in refused(app, admin, 'set_member_role', project='alpha', email='solo@example.com', role='king')
    assert 'not a member' in refused(app, admin, 'set_member_role', project='alpha', email='nobody@example.com', role='viewer')
    confirmed(app, owner, 'remove_member', project='alpha', email='solo@example.com')
    assert 'solo@example.com' not in member_roles(conn, team)
    assert audit.rows(conn, 'member.remove')[-1]['detail']['via'] == 'mcp'


def test_an_admin_manages_any_project(team, conn, app):
    ok(app, token(conn, 'admin'), 'set_member_role', project='alpha', email='viewer@example.com', role='developer')
    assert member_roles(conn, team)['viewer@example.com'] == 'developer'


def test_project_settings(team, conn, app):
    owner, manager = token(conn, 'owner'), token(conn, 'manager')
    for name, args in (('set_project_repo', {'repo_url': NEW_REPO}), ('set_project_autonomy', {'autonomy': 'manual'}),
                       ('set_share_frictions', {'share': False}), ('set_client_options', {'client_links': True})):
        assert 'only owners' in refused(app, manager, name, project='alpha', **args), name
    assert ok(app, owner, 'set_project_repo', project='alpha', repo_url=NEW_REPO)['repo_url'] == NEW_REPO
    assert projects.get_by_slug(conn, 'alpha')['repo_url'] == NEW_REPO
    assert audit.rows(conn, 'project.repo_url')[-1]['detail']['via'] == 'mcp'
    assert ok(app, owner, 'set_project_autonomy', project='alpha', autonomy='manual')['was'] == 'auto'
    assert projects.get_by_slug(conn, 'alpha')['autonomy'] == 'manual'
    ok(app, owner, 'set_share_frictions', project='alpha', share=False)
    ok(app, owner, 'set_client_options', project='alpha', client_links=True, client_shows_cost=True)
    row = projects.get_by_slug(conn, 'alpha')
    assert row['client_links'] == 1 and row['client_shows_cost'] == 1 and row['share_frictions'] == 0
    assert 'give client_shows_cost, client_shows_tokens or client_links' in refused(app, owner, 'set_client_options', project='alpha')
    assert audit.rows(conn, 'project.client_links')[-1]['detail']['to'] is True


def test_a_bad_repo_address_is_refused(team, conn, app):
    out = refused(app, token(conn, 'owner'), 'set_project_repo', project='alpha',
                  repo_url='https://user:secret@github.com/example/alpha.git')
    assert 'secret' not in out and projects.get_by_slug(conn, 'alpha')['repo_url'] != 'https://user:secret@github.com/example/alpha.git'


def test_only_site_admins_create_projects_and_manage_accounts(team, conn, app):
    owner, admin = token(conn, 'owner'), token(conn, 'admin')
    calls = (('create_project', {'slug': 'gamma', 'name': 'Gamma', 'repo_url': 'https://github.com/example/gamma.git'}),
             ('list_accounts', {}), ('create_account', {'email': 'new@example.com'}),
             ('set_account_role', {'email': 'viewer@example.com', 'role': 'admin'}),
             ('set_account_disabled', {'email': 'viewer@example.com', 'disabled': True}),
             ('set_account_name', {'email': 'viewer@example.com', 'name': 'V'}),
             ('account_link', {'email': 'viewer@example.com'}), ('revoke_account_tokens', {'email': 'viewer@example.com'}),
             ('list_frictions', {}), ('mute_friction', {'signature': 'x', 'reason': 'y'}),
             ('unmute_friction', {'signature': 'x'}))
    for name, args in calls:
        assert 'only site admins' in refused(app, owner, name, **args), name
    assert projects.get_by_slug(conn, 'gamma') is None and accounts.find_by_email(conn, 'new@example.com') is None
    assert ok(app, admin, 'create_project', **calls[0][1])['slug'] == 'gamma'
    assert projects.get_by_slug(conn, 'gamma') and audit.rows(conn, 'project.create')[-1]['detail']['via'] == 'mcp'
    refused(app, admin, 'create_project', slug='delta', name='Delta')                 # a repository address is required
    assert projects.get_by_slug(conn, 'delta') is None


def test_admin_account_tools(team, conn, app):
    admin = token(conn, 'admin')
    listed = ok(app, admin, 'list_accounts')
    assert listed['total'] == 5 and {a['email'] for a in listed['accounts']} >= {'owner@example.com', 'admin@example.com'}
    assert [a['email'] for a in ok(app, admin, 'list_accounts', q='VIEW')['accounts']] == ['viewer@example.com']
    made = ok(app, admin, 'create_account', email='fresh@example.com', role='user')
    assert '/invite/' in made['invite']['link'] and accounts.find_by_email(conn, 'fresh@example.com')['role'] == 'user'
    refused(app, admin, 'create_account', email='fresh@example.com')                  # that email already has an account
    assert ok(app, admin, 'set_account_name', email='fresh@example.com', name='Fresh Person')['name'] == 'Fresh Person'
    assert ok(app, admin, 'set_account_role', email='fresh@example.com', role='admin')['role'] == 'admin'
    assert accounts.find_by_email(conn, 'fresh@example.com')['role'] == 'admin'
    assert audit.rows(conn, 'account.role')[-1]['detail']['via'] == 'mcp'
    assert 'no account' in refused(app, admin, 'set_account_role', email='ghost@example.com', role='user')


def test_disabling_an_account_and_revoking_tokens_stops_its_claude(team, conn, app):
    admin, viewer, manager = token(conn, 'admin'), token(conn, 'viewer'), token(conn, 'manager')
    assert rpc(app, viewer, 'ping').status_code == 200
    confirmed(app, admin, 'set_account_disabled', email='viewer@example.com', disabled=True)
    assert rpc(app, viewer, 'ping').status_code == 401
    out = confirmed(app, admin, 'revoke_account_tokens', email='manager@example.com')
    assert out['revoked'] >= 1 and rpc(app, manager, 'ping').status_code == 401
    assert audit.rows(conn, 'personal_token.revoke_all')[-1]['detail']['via'] == 'mcp'


def test_a_reset_link_for_someone_else_only(team, conn, app):
    admin = token(conn, 'admin')
    out = ok(app, admin, 'account_link', email='owner@example.com')
    assert out['link']['kind'] == 'reset' and '/invite/' in out['link']['link']
    assert 'own password' in refused(app, admin, 'account_link', email='admin@example.com')


def test_frictions_for_admins(team, conn, app):
    admin = token(conn, 'admin')
    assert ok(app, admin, 'list_frictions') == {'total': 0, 'frictions': []}
    assert 'no friction' in refused(app, admin, 'mute_friction', signature='nope', reason='noise')
    assert 'no friction' in refused(app, admin, 'unmute_friction', signature='nope')


def test_everyone_sets_their_own_name(team, conn, app):
    assert ok(app, token(conn, 'viewer'), 'set_my_name', name='Vera Viewer')['name'] == 'Vera Viewer'
    assert acct(conn, 'viewer')['name'] == 'Vera Viewer'
    assert audit.rows(conn, 'account.name')[-1]['detail']['via'] == 'mcp'


def test_a_read_token_runs_none_of_the_admin_writes(team, conn, app):
    read = token(conn, 'admin', access='read')
    for tool_name in ('add_member', 'create_project', 'create_account', 'set_account_disabled', 'set_my_name'):
        assert 'read only' in refused(app, read, tool_name)          # the access check comes before the arguments
    assert ok(app, read, 'list_accounts')['total'] == 5
    assert 'create_account' not in [t['name'] for t in rpc(app, read, 'tools/list').get_json()['result']['tools']]
    assert mcp.TOOLS['create_account']['level'] == 'write'
