"""Central service: workspaces are the tenants (decision record 0016, sections 2 and 3). A person sees and reaches only the
projects of the workspaces they belong to: 404 on every page, API route, MCP tool and token, never 403; a workspace's owner
or admin manages only their workspace; the platform admin passes everywhere; a disabled workspace shuts its members out;
and a database from before init-db (no workspace tables, a NULL `workspace_id`) behaves as one default workspace."""
import json
import re

import pytest

from central import (accounts, audit, db as dbmod, mcp, notifications, org, personal, projects, reports,
                     tokens, workspaces)

from .test_access import PW, new_client, signed_in, token as csrf_of
from .test_mcp import call, ok, refused
from .test_tasks import START

AT = '2026-11-02T09:00:00Z'
REPO = 'https://github.com/example/%s.git'


@pytest.fixture
def conn(app, db_url):
    app.config['CLOCK'] = lambda: START
    c = dbmod.connect(db_url)
    yield c
    c.close()


def person(conn, who, role='user'):
    return accounts.create(conn, '%s@example.com' % who, PW, role=role, join_default=False)


class World(dict):
    """Workspaces acme (A) and bolt (B) with a project each, plus the people described in `world`."""

    def client(self, who):
        if who not in self._clients:
            self._clients[who] = signed_in(self['app'], '%s@example.com' % who)
        return self._clients[who]

    def post(self, who, path, **data):
        c = self.client(who)
        data['csrf_token'] = csrf_of(c, '/my')
        return c.post(path, data=data)

    def mcp(self, who):
        return mcp.create_token(self['conn'], self['a'][who], 'Claude', 'full', 90, START)[0]

    def personal(self, who):
        return personal.create_token(self['conn'], self['a'][who]['id'], who, START)


@pytest.fixture
def world(app, conn):
    """acme: a_owner (Project Manager of pa), a_dev (developer in pa), a_wsadmin (workspace admin, in no project).
    bolt: b_owner (Project Manager of pb), b_dev. root: the platform admin. Nobody is in the default workspace."""
    w = World(app=app, conn=conn)
    w._clients = {}
    w['a'] = {who: person(conn, who) for who in ('a_owner', 'a_dev', 'a_wsadmin', 'b_owner', 'b_dev')}
    w['a']['root'] = person(conn, 'root', role='admin')
    w['acme'] = workspaces.create(conn, 'Acme', 'acme', 'team', None, AT)
    w['bolt'] = workspaces.create(conn, 'Bolt', 'bolt', 'team', None, AT)
    w['pa'] = projects.create(conn, 'pa', 'Project A', AT, REPO % 'pa', workspace_id=w['acme']['id'])
    w['pb'] = projects.create(conn, 'pb', 'Project B', AT, REPO % 'pb', workspace_id=w['bolt']['id'])
    workspaces.add_member(conn, w['acme']['id'], w['a']['a_wsadmin'], 'admin', AT)
    for who, role in (('a_owner', 'owner'), ('a_dev', 'developer')):
        projects.add_member(conn, w['pa']['id'], '%s@example.com' % who, role, AT)
    for who, role in (('b_owner', 'owner'), ('b_dev', 'developer')):
        projects.add_member(conn, w['pb']['id'], '%s@example.com' % who, role, AT)
    return w


def add_task(world, project='pb', who='b_owner', title='Secret export'):
    resp = world.post(who, '/projects/%s/tasks' % project, title=title, description='Details nobody outside may read.')
    assert resp.status_code == 302, resp.get_data(as_text=True)
    return int(resp.headers['Location'].split('?', 1)[0].rsplit('/', 1)[1])


# ---------- the data layer ----------

def test_the_default_workspace_exists_after_init_db_and_a_null_project_belongs_to_it(app, conn):
    default = workspaces.get_by_slug(conn, 'default')
    assert (default['id'], default['name'], default['kind'], default['disabled']) == (workspaces.DEFAULT_ID, 'Default', 'team', 0)
    project = projects.create(conn, 'plain', 'Plain', AT, REPO % 'plain')
    assert workspaces.workspace_id_of({'workspace_id': None}) == workspaces.DEFAULT_ID
    assert workspaces.of_project(conn, project)['slug'] == 'default'


def test_workspace_slugs_and_names_are_checked(conn):
    for slug in ('', 'Has Space', '-lead', 'trail-', 'admin', 'new', 'x' * 65):
        with pytest.raises(workspaces.WorkspaceError):
            workspaces.create(conn, 'Name', slug, 'team', None, AT)
    with pytest.raises(workspaces.WorkspaceError):
        workspaces.create(conn, '   ', 'ok-slug', 'team', None, AT)
    workspaces.create(conn, 'One', 'one', 'team', None, AT)
    with pytest.raises(workspaces.WorkspaceError):                      # one slug, one workspace
        workspaces.create(conn, 'Two', 'one', 'team', None, AT)
    with pytest.raises(workspaces.WorkspaceError):                      # a personal one is made with its account
        workspaces.create(conn, 'Mine', 'mine', 'personal', None, AT)


# ---------- the membership model: accounts made by library callers keep working ----------

def test_a_fixture_style_account_still_reaches_a_project_of_the_default_workspace(app, conn):
    """accounts.create + projects.add_member, as every older test does: the account joins the default workspace, the
    project is the default one's (NULL or default id), and nothing changes for the person."""
    accounts.create(conn, 'old@example.com', PW)
    project = projects.create(conn, 'plain', 'Plain', AT, REPO % 'plain')
    projects.add_member(conn, project['id'], 'old@example.com', 'developer', AT)
    old = accounts.find_by_email(conn, 'old@example.com')
    assert workspaces.member_role(conn, workspaces.DEFAULT_ID, old['id']) == 'member'
    assert projects.effective_role(conn, project, old) == 'developer'
    assert [p['slug'] for p in projects.visible_to(conn, old)] == ['plain']
    page = signed_in(app, 'old@example.com').get('/projects/plain/tasks')
    assert page.status_code == 200


def test_a_null_workspace_id_is_the_default_workspace(app, conn):
    accounts.create(conn, 'old@example.com', PW)
    project = projects.create(conn, 'plain', 'Plain', AT, REPO % 'plain')
    projects.add_member(conn, project['id'], 'old@example.com', 'viewer', AT)
    conn.execute('UPDATE project SET workspace_id = NULL WHERE id = ?', (project['id'],))
    conn.commit()
    project = projects.get_by_slug(conn, 'plain')
    assert project['workspace_id'] is None
    old = accounts.find_by_email(conn, 'old@example.com')
    assert projects.effective_role(conn, project, old) == 'viewer'
    assert workspaces.standing(conn, project, old) == 'member'
    other = person(conn, 'elsewhere')                                   # in no workspace at all
    assert projects.effective_role(conn, project, other) is None
    assert signed_in(app, 'old@example.com').get('/projects/plain/tasks').status_code == 200
    assert signed_in(app, 'elsewhere@example.com').get('/projects/plain/tasks').status_code == 404


def test_removing_a_person_from_the_default_workspace_removes_their_access(app, conn):
    accounts.create(conn, 'old@example.com', PW)
    accounts.create(conn, 'boss@example.com', PW, role='admin')
    project = projects.create(conn, 'plain', 'Plain', AT, REPO % 'plain')
    projects.add_member(conn, project['id'], 'old@example.com', 'owner', AT)
    old = accounts.find_by_email(conn, 'old@example.com')
    c = signed_in(app, 'old@example.com')
    assert c.get('/projects/plain/tasks').status_code == 200
    workspaces.remove_member(conn, workspaces.DEFAULT_ID, old['id'])
    assert c.get('/projects/plain/tasks').status_code == 404
    assert projects.visible_to(conn, old) == []
    assert projects.get_by_slug(conn, 'plain') is not None             # the project and its data are kept


def test_without_the_workspace_tables_everything_works_as_before(app, db_url):
    """Code deployed before init-db: no workspace tables and no `project.workspace_id`. Every enabled account is a member
    of the one default workspace, nothing is disabled and nothing raises."""
    c = dbmod.connect(db_url)
    for table in ('workspace_member', 'workspace'):
        c.execute('DROP TABLE %s' % table)
    c.execute('ALTER TABLE project DROP COLUMN workspace_id')
    c.commit()
    c.close()
    app = __import__('central').create_app({'TESTING': True, 'DATABASE_URL': db_url})
    app.config['CLOCK'] = lambda: START
    c = dbmod.connect(db_url)
    try:
        assert workspaces.ready(c) is False
        accounts.create(c, 'old@example.com', PW)
        accounts.create(c, 'boss@example.com', PW, role='admin')
        project = projects.create(c, 'plain', 'Plain', AT, REPO % 'plain')
        projects.add_member(c, project['id'], 'old@example.com', 'developer', AT)
        old = accounts.find_by_email(c, 'old@example.com')
        assert workspaces.get_by_slug(c, 'default')['name'] == 'Default'
        assert workspaces.is_disabled(c, project) is False
        assert workspaces.memberships(c, old['id']) is None
        assert projects.effective_role(c, project, old) == 'developer'
        assert [p['slug'] for p in projects.visible_to(c, old)] == ['plain']
        assert workspaces.labels(c, old) == {}
        assert [w['slug'] for w in workspaces.workspaces_of(c, old)] == ['default']
        assert signed_in(app, 'old@example.com').get('/projects/plain/tasks').status_code == 200
        assert signed_in(app, 'old@example.com').get('/projects').status_code == 200
        assert signed_in(app, 'boss@example.com').get('/admin/workspaces').status_code == 200
        with pytest.raises(workspaces.WorkspaceError, match='init-db'):
            workspaces.create(c, 'Acme', 'acme', 'team', None, AT)
        assert 'database update' in refused_mcp_text(app, c, 'boss', 'create_personal_account')
    finally:
        c.close()


def refused_mcp_text(app, c, who, tool_name, **arguments):
    raw = mcp.create_token(c, accounts.find_by_email(c, '%s@example.com' % who), 'Claude', 'full', 90, START)[0]
    return refused(app, raw, tool_name, email='new@example.com', **arguments)


# ---------- init-db backfill ----------

def test_the_backfill_is_idempotent_and_keeps_every_project_and_membership_reachable(app, conn):
    team_owner = person(conn, 'team_owner')
    b_only = person(conn, 'b_only')
    old = accounts.create(conn, 'old@example.com', PW, join_default=False)
    boss = accounts.create(conn, 'boss@example.com', PW, role='admin', join_default=False)
    agent = accounts.create_agent(conn, 'builder-1', 'Builder', old)
    bolt = workspaces.create(conn, 'Bolt', 'bolt', 'team', None, AT)
    solo = accounts.create(conn, 'solo@example.com', PW, join_default=False)
    solo_ws = workspaces.create_personal(conn, solo, 'Solo', None, AT)
    # a database from before: projects without a workspace, accounts without a membership
    legacy = projects.create(conn, 'legacy', 'Legacy', AT, REPO % 'legacy')
    projects.add_member(conn, legacy['id'], 'old@example.com', 'developer', AT)
    in_bolt = projects.create(conn, 'inbolt', 'In bolt', AT, REPO % 'inbolt', workspace_id=bolt['id'])
    projects.add_member(conn, in_bolt['id'], 'b_only@example.com', 'developer', AT)
    conn.execute('UPDATE project SET workspace_id = NULL WHERE id = ?', (legacy['id'],))
    conn.execute('DELETE FROM workspace_member WHERE account_id IN (?, ?, ?)', (old['id'], boss['id'], agent['id']))
    conn.commit()

    first = workspaces.backfill(conn, AT)
    conn.commit()
    assert first['projects'] == 1 and first['accounts'] == 3 and first['agents'] == 1      # old, boss, team_owner; the agent
    assert projects.get_by_slug(conn, 'legacy')['workspace_id'] == workspaces.DEFAULT_ID
    assert workspaces.member_role(conn, workspaces.DEFAULT_ID, boss['id']) == 'owner'
    assert workspaces.member_role(conn, workspaces.DEFAULT_ID, old['id']) == 'member'
    assert workspaces.member_role(conn, workspaces.DEFAULT_ID, agent['id']) == 'member'    # the owner's (default) workspace
    assert [p['slug'] for p in projects.visible_to(conn, old)] == ['legacy']

    rows = lambda: conn.query('SELECT workspace_id, account_id, role FROM workspace_member ORDER BY 1, 2')
    before = rows()
    second = workspaces.backfill(conn, AT)
    conn.commit()
    assert second == {'projects': 0, 'accounts': 0, 'agents': 0, 'repaired': 0}
    assert rows() == before
    assert workspaces.member_role(conn, workspaces.DEFAULT_ID, b_only['id']) is None        # not pulled into default
    assert workspaces.member_role(conn, workspaces.DEFAULT_ID, solo['id']) is None          # nor a personal account
    assert workspaces.member_role(conn, bolt['id'], b_only['id']) == 'member'
    assert workspaces.member_role(conn, solo_ws['id'], solo['id']) == 'owner'
    assert workspaces.member_role(conn, workspaces.DEFAULT_ID, team_owner['id']) == 'member'


def test_the_backfill_repairs_a_project_member_who_lacks_the_workspace_membership(app, conn):
    bolt = workspaces.create(conn, 'Bolt', 'bolt', 'team', None, AT)
    project = projects.create(conn, 'pb', 'PB', AT, REPO % 'pb', workspace_id=bolt['id'])
    stray = person(conn, 'stray')
    conn.execute('INSERT INTO member (project_id, account_id, role, created_at) VALUES (?, ?, ?, ?)',
                 (project['id'], stray['id'], 'viewer', AT))
    conn.commit()
    assert projects.effective_role(conn, project, stray) is None
    assert workspaces.backfill(conn, AT)['repaired'] == 1
    conn.commit()
    assert projects.effective_role(conn, project, stray) == 'viewer'


def test_init_db_runs_the_backfill_twice_without_changing_anything(app, db_url, conn, world):
    dbmod.init_db(db_url)                                   # the first run adopts the platform admin (no membership yet)
    before = (conn.query('SELECT * FROM workspace_member ORDER BY workspace_id, account_id'),
              conn.query('SELECT id, workspace_id FROM project ORDER BY id'))
    dbmod.init_db(db_url)
    dbmod.init_db(db_url)
    after = (conn.query('SELECT * FROM workspace_member ORDER BY workspace_id, account_id'),
             conn.query('SELECT id, workspace_id FROM project ORDER BY id'))
    assert before == after
    assert dbmod.last_workspace_backfill == {'projects': 0, 'accounts': 0, 'agents': 0, 'repaired': 0}


# ---------- isolation: web pages ----------

def concrete(rule):
    """The rule's URL with every converter filled in (the project slug is left to the caller)."""
    path = rule.rule
    for name, converter in rule._converters.items():
        fill = '1' if type(converter).__name__ == 'IntegerConverter' else 'x1'
        path = path.replace('<%s:%s>' % (type(converter).__name__.replace('Converter', '').lower(), name), fill)
        path = re.sub(r'<(?:\w+:)?%s>' % name, '{slug}' if name == 'slug' else fill, path)
    return path


def project_rules(app, method):
    return sorted((r for r in app.url_map.iter_rules()
                   if r.rule.startswith('/projects/<slug>') and method in r.methods), key=lambda r: r.rule)


def test_a_member_of_one_workspace_gets_404_on_every_project_page_of_another(world):
    n = add_task(world)
    paths = [concrete(r).format(slug='pb') for r in project_rules(world['app'], 'GET')]
    assert len(paths) > 20
    ok_for_owner = [p for p in paths if world.client('b_owner').get(p).status_code == 200]
    assert len(ok_for_owner) > 10, 'the crawl must prove pages exist: only %r answered 200' % ok_for_owner
    assert world.client('b_owner').get('/projects/pb/tasks/%d' % n).status_code == 200
    for who in ('a_owner', 'a_dev', 'a_wsadmin'):
        c = world.client(who)
        for path in paths:
            assert c.get(path).status_code == 404, (who, path)
        assert c.get('/projects/nope').status_code == 404                  # the same answer as for a project that is not there
    assert world.client('root').get('/projects/pb/tasks').status_code == 200


def test_a_member_of_one_workspace_gets_404_on_every_project_post_of_another(world):
    add_task(world)
    paths = [concrete(r).format(slug='pb') for r in project_rules(world['app'], 'POST')]
    assert len(paths) > 30
    before = (conn_count(world, 'project_task'), conn_count(world, 'member'), conn_count(world, 'token'))
    for who in ('a_owner', 'a_wsadmin'):
        for path in paths:
            assert world.post(who, path).status_code == 404, (who, path)
    assert before == (conn_count(world, 'project_task'), conn_count(world, 'member'), conn_count(world, 'token'))


def conn_count(world, table):
    return world['conn'].query_one('SELECT COUNT(*) AS n FROM %s' % table)['n']


def test_the_projects_list_shows_only_the_workspaces_own_projects(world):
    page = world.client('a_owner').get('/projects').get_data(as_text=True)
    assert 'Project A' in page and 'Project B' not in page
    page = world.client('a_wsadmin').get('/projects').get_data(as_text=True)
    assert 'Project A' in page and 'Project B' not in page
    page = world.client('root').get('/projects').get_data(as_text=True)
    assert 'Project A' in page and 'Project B' in page


def test_adding_a_member_from_another_workspace_adds_the_workspace_membership(world):
    conn = world['conn']
    b_dev = world['a']['b_dev']
    assert workspaces.member_role(conn, world['acme']['id'], b_dev['id']) is None
    resp = world.post('a_owner', '/projects/pa/members', email='b_dev@example.com')
    assert resp.status_code in (200, 302), resp.get_data(as_text=True)
    assert workspaces.member_role(conn, world['acme']['id'], b_dev['id']) == 'member'
    assert workspaces.member_role(conn, world['bolt']['id'], b_dev['id']) == 'member'           # still in bolt as well
    assert projects.effective_role(conn, world['pa'], b_dev) == 'developer'
    [row] = audit.rows(conn, 'workspace.member.add')
    assert row['detail']['workspace_id'] == world['acme']['id'] and row['detail']['email'] == 'b_dev@example.com'
    assert world.client('b_dev').get('/projects/pb/tasks').status_code == 200                           # their own is untouched


def test_a_project_cannot_take_a_member_into_a_personal_workspace(world):
    conn = world['conn']
    solo = person(conn, 'solo')
    ws = workspaces.create_personal(conn, solo, 'Solo', None, AT)
    own = projects.create(conn, 'solo-app', 'Solo app', AT, REPO % 'solo-app', workspace_id=ws['id'])
    with pytest.raises(projects.ProjectError):
        projects.add_member(conn, own['id'], 'a_dev@example.com', 'developer', AT)
    assert projects.member_role(conn, own['id'], world['a']['a_dev']['id']) is None
    assert workspaces.member_role(conn, ws['id'], world['a']['a_dev']['id']) is None


def test_agents_and_the_supervisor_are_added_to_a_workspace_by_the_platform_admin_only(world):
    conn = world['conn']
    agent = accounts.create_agent(conn, 'builder-1', 'Builder', world['a']['b_owner'])        # joins bolt with its owner
    assert workspaces.member_role(conn, world['bolt']['id'], agent['id']) == 'member'
    assert workspaces.member_role(conn, world['acme']['id'], agent['id']) is None
    with pytest.raises(projects.ProjectError):                                              # not by an acme owner
        projects.add_member(conn, world['pa']['id'], agent['email'], 'developer', AT, by=world['a']['a_owner'])
    assert projects.member_role(conn, world['pa']['id'], agent['id']) is None
    resp = world.post('a_wsadmin', '/workspaces/acme/members', email=agent['email'], role='member')
    assert resp.status_code == 400
    assert workspaces.member_role(conn, world['acme']['id'], agent['id']) is None
    added = projects.add_member(conn, world['pa']['id'], agent['email'], 'developer', AT, by=world['a']['root'])
    assert added['workspace_added'] is True
    assert workspaces.member_role(conn, world['acme']['id'], agent['id']) == 'member'


# ---------- isolation: the tools and tokens ----------

def test_personal_tokens_reach_only_the_projects_of_their_workspaces(world):
    n = add_task(world)
    mine, theirs = world.personal('a_owner'), world.personal('b_owner')
    app = world['app']

    def get(raw, path):
        return new_client(app).get(path, headers={'Authorization': 'Bearer ' + raw})
    assert get(theirs, '/api/v1/tasks?project=pb').status_code == 200
    assert get(mine, '/api/v1/tasks?project=pa').status_code == 200
    for path in ('/api/v1/tasks?project=pb', '/api/v1/tasks/%d?project=pb' % n,
                 '/api/v1/tasks?repo=' + projects.repo_key(REPO % 'pb')):
        resp = get(mine, path)
        assert resp.status_code == 403, path
        assert 'Secret export' not in resp.get_data(as_text=True)
    assert get(mine, '/api/v1/tasks?project=nope').status_code == 403                       # the same answer as an unknown project
    assert get(theirs, '/api/v1/tasks?repo=' + projects.repo_key(REPO % 'pb')).status_code == 200
    assert [p['slug'] for p in get(mine, '/api/v1/projects').get_json()['projects']] == ['pa']
    assert [p['slug'] for p in get(world.personal('root'), '/api/v1/projects').get_json()['projects']] == ['pa', 'pb']


def test_project_tokens_work_for_their_own_project_only(world):
    conn, app = world['conn'], world['app']
    raw_a = tokens.create(conn, world['pa']['id'], ['pull'], world['a']['a_owner']['id'], START)[0]
    raw_b = tokens.create(conn, world['pb']['id'], ['pull'], world['a']['b_owner']['id'], START)[0]

    def get(raw, query=''):
        return new_client(app).get('/api/v1/project' + query, headers={'Authorization': 'Bearer ' + raw})
    assert get(raw_a).status_code == 200 and get(raw_a, '?project=pa').status_code == 200
    assert get(raw_a).get_json()['slug'] == 'pa' and get(raw_b).get_json()['slug'] == 'pb'
    assert get(raw_a, '?project=pb').status_code == 403 and get(raw_b, '?project=pa').status_code == 403
    assert 'pb' not in get(raw_a, '?project=pb').get_data(as_text=True).replace('project', '')
    deliveries = new_client(app).get('/api/v1/deliveries/pending', headers={'Authorization': 'Bearer ' + raw_a})
    assert deliveries.status_code == 200


def test_mcp_tokens_see_only_their_workspaces_projects(world):
    app = world['app']
    mine = world.mcp('a_owner')
    out = ok(app, mine, 'list_projects')
    assert [p['slug'] for p in out['projects']] == ['pa']
    assert 'workspace' not in out['projects'][0]                                           # one workspace: nothing to tell apart
    assert [p['slug'] for p in ok(app, world.mcp('root'), 'list_projects')['projects']] == ['pa', 'pb']
    assert [p['slug'] for p in ok(app, world.mcp('a_wsadmin'), 'list_projects')['projects']] == ['pa']
    me = ok(app, mine, 'whoami')
    assert [w['slug'] for w in me['workspaces']] == ['acme']
    assert 'bolt' not in str(me)


def project_tools():
    return sorted(name for name, t in mcp.TOOLS.items() if 'project' in t['inputSchema'].get('properties', {}))


def dummy(schema):
    kind = schema.get('type')
    if 'enum' in schema:
        return schema['enum'][0]
    return {'string': 'x', 'integer': 1, 'number': 1, 'boolean': True, 'array': [], 'object': {}}.get(kind, 'x')


EXTRA = {'add_todo': {'title': 'x'}, 'edit_task': {'title': 'x'}, 'update_todo': {'title': 'x'}}


def tool_args(name, slug):
    schema = mcp.TOOLS[name]['inputSchema']
    args = {key: dummy(spec) for key, spec in schema.get('properties', {}).items() if key in schema.get('required', [])}
    args.update(EXTRA.get(name, {}))
    args['project'] = slug
    return args


def test_the_foreign_project_check_really_runs_for_nearly_every_tool(world):
    """The parametrised test below is only worth something when most tools reach the project lookup with the dummy
    arguments; count them, so a change to the dummies cannot quietly turn it into a test of validation messages."""
    raw = world.mcp('a_owner')
    reached = [name for name in project_tools() if 'project' in mcp.TOOLS[name]['inputSchema'].get('required', [])
               and "no project 'pb'" in str(call(world['app'], raw, name, **tool_args(name, 'pb'))[1])]
    assert len(reached) >= 45, reached


@pytest.mark.parametrize('name', project_tools())
def test_every_mcp_project_tool_says_the_same_for_a_foreign_project_as_for_none(world, name):
    """For a project of another workspace a tool answers exactly as for a project that does not exist: nothing about the
    foreign project is said or done. (A few tools take `project` only as an optional filter or link; they answer the
    same for both as well.)"""
    app, conn = world['app'], world['conn']
    required = 'project' in mcp.TOOLS[name]['inputSchema'].get('required', [])
    seen = 0
    for who in ('a_owner', 'a_wsadmin'):
        raw = world.mcp(who)
        error_b, text_b = call(app, raw, name, **tool_args(name, 'pb'))
        error_n, text_n = call(app, raw, name, **tool_args(name, 'nope'))
        assert error_b == error_n, (name, who, text_b, text_n)
        if name != 'add_todo':                                                                # (its answer carries a new number)
            assert json.dumps(text_b).replace('pb', 'nope') == json.dumps(text_n).replace('pb', 'nope'), (name, who)
        if required and "no project 'nope'" in str(text_n):
            assert "no project 'pb'" in str(text_b), (name, who, text_b)
        seen += "no project 'nope'" in str(text_n)
    if required and seen:
        error, text = call(app, world.mcp('b_owner'), name, **tool_args(name, 'pb'))
        assert "no project 'pb'" not in str(text), (name, text)                              # the owner's own project is found
    assert conn.query_one('SELECT COUNT(*) AS n FROM todo WHERE project_id IS NOT NULL')['n'] == 0   # nothing was linked


def test_mcp_whoami_and_list_workspaces_show_the_persons_workspaces(world):
    conn, app = world['conn'], world['app']
    workspaces.add_member(conn, world['bolt']['id'], world['a']['a_dev'], 'member', AT)
    raw = world.mcp('a_dev')
    out = ok(app, raw, 'list_workspaces')['workspaces']
    assert [(w['slug'], w['can_manage']) for w in out] == [('acme', False), ('bolt', False)]
    assert ok(app, raw, 'whoami')['workspaces'] == out
    projects_out = ok(app, raw, 'list_projects')['projects']
    assert [(p['slug'], p['workspace']) for p in projects_out] == [('pa', 'Acme')]            # two workspaces: a label shows
    boss = ok(app, world.mcp('a_wsadmin'), 'list_workspaces')['workspaces']
    assert [(w['slug'], w['can_manage']) for w in boss] == [('acme', True)]
    every = ok(app, world.mcp('root'), 'list_workspaces')['workspaces']
    assert {w['slug'] for w in every} == {'acme', 'bolt', 'default'} and all(w['can_manage'] for w in every)
    assert next(w for w in every if w['slug'] == 'acme')['members'] == 3


def test_the_mcp_create_project_takes_a_workspace_and_a_workspace_admin_may_not_use_another(world):
    app = world['app']
    out = ok(app, world.mcp('root'), 'create_project', slug='pc', name='PC', repo_url=REPO % 'pc', workspace='bolt')
    assert projects.get_by_slug(world['conn'], 'pc')['workspace_id'] == world['bolt']['id'], out
    assert 'workspace' in refused(app, world.mcp('root'), 'create_project', slug='pd', name='PD', repo_url=REPO % 'pd', workspace='nope').lower()


# ---------- isolation: workspace admins, the platform admin and disabled workspaces ----------

def test_a_workspace_admin_manages_only_their_workspace(world):
    assert world.client('a_wsadmin').get('/workspaces/acme').status_code == 200
    assert world.client('a_wsadmin').get('/workspaces/bolt').status_code == 404
    assert world.client('a_wsadmin').get('/workspaces/nope').status_code == 404
    page = world.client('a_wsadmin').get('/workspaces/acme').get_data(as_text=True)
    assert 'a_owner@example.com' in page and 'Project A' in page
    assert 'b_owner@example.com' not in page and 'Project B' not in page
    for who in ('a_owner', 'a_dev', 'b_owner'):                                   # members without a manager role: 404
        assert world.client(who).get('/workspaces/acme').status_code == 404
    root = world.client('root').get('/workspaces/bolt')
    assert root.status_code == 200 and 'b_owner@example.com' in root.get_data(as_text=True)


def test_a_workspace_admin_is_the_project_manager_of_every_project_in_their_workspace_only(world):
    conn = world['conn']
    admin = world['a']['a_wsadmin']
    assert projects.effective_role(conn, world['pa'], admin) == 'owner'
    assert projects.effective_role(conn, world['pb'], admin) is None
    assert projects.member_role(conn, world['pa']['id'], admin['id']) is None                # raw membership: none
    assert [p['slug'] for p in projects.visible_to(conn, admin)] == ['pa']
    assert world.client('a_wsadmin').get('/projects/pa/settings/members').status_code == 200
    second = projects.create(conn, 'pa2', 'Project A2', AT, REPO % 'pa2', workspace_id=world['acme']['id'])
    assert projects.effective_role(conn, second, admin) == 'owner'                           # a new project is theirs at once


@pytest.mark.parametrize('who', ['a_wsadmin', 'a_owner'])
def test_the_platform_admin_pages_are_404_to_everyone_else(world, who):
    app = world['app']
    paths = sorted(r.rule for r in app.url_map.iter_rules()
                   if r.rule.startswith('/admin') and 'GET' in r.methods and '<' not in r.rule)
    assert '/admin/accounts' in paths and '/admin/workspaces' in paths
    for path in paths:
        assert world.client(who).get(path).status_code == 404, path
    assert world.client('root').get('/admin/accounts').status_code == 200


def test_the_platform_admin_sees_every_workspace_and_every_account(world):
    page = world.client('root').get('/admin/workspaces').get_data(as_text=True)
    assert 'acme' in page and 'bolt' in page and 'default' in page
    accounts_page = world.client('root').get('/admin/accounts').get_data(as_text=True)
    assert 'a_owner@example.com' in accounts_page and 'b_owner@example.com' in accounts_page


def test_the_workspace_pages_are_for_the_platform_admin_only_where_they_say_so(world):
    for who in ('a_wsadmin', 'a_owner', 'b_owner'):
        c = world.client(who)
        assert c.get('/admin/workspaces').status_code == 404
        assert world.post(who, '/admin/workspaces', name='Evil', slug='evil').status_code == 404
        assert world.post(who, '/admin/workspaces/acme/disabled', disabled='1', confirm='1').status_code == 404
    assert workspaces.get_by_slug(world['conn'], 'evil') is None
    assert workspaces.get_by_slug(world['conn'], 'acme')['disabled'] == 0


def test_the_platform_admin_makes_a_workspace_and_it_is_audited(world):
    conn = world['conn']
    resp = world.post('root', '/admin/workspaces', name='Charlie Co', slug='Charlie')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/workspaces/charlie')
    row = workspaces.get_by_slug(conn, 'charlie')
    assert (row['name'], row['kind'], row['disabled']) == ('Charlie Co', 'team', 0)
    assert audit.rows(conn, 'workspace.create')[-1]['detail']['slug'] == 'charlie'
    again = world.post('root', '/admin/workspaces', name='Other', slug='charlie')
    assert again.status_code == 400 and 'already exists' in again.get_data(as_text=True)
    assert audit.rows(conn, 'workspace.create.refused')


def test_a_disabled_workspace_gives_its_members_404_and_stops_its_tokens_and_links(world):
    conn, app = world['conn'], world['app']
    n = add_task(world)
    raw_art = tokens.create(conn, world['pb']['id'], ['pull'], world['a']['b_owner']['id'], START)[0]
    raw_mcp, raw_arp = world.mcp('b_owner'), world.personal('b_owner')
    conn.execute('UPDATE project SET client_links = 1 WHERE id = ?', (world['pb']['id'],))
    conn.execute("UPDATE project_task SET status = 'done' WHERE project_id = ? AND number = ?", (world['pb']['id'], n))
    row = conn.query_one('SELECT id FROM project_task WHERE project_id = ? AND number = ?', (world['pb']['id'], n))
    conn.execute('INSERT INTO task_share (id, project_id, task_id, token_hash, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?)',
                 ('s1', world['pb']['id'], row['id'], reports._hash('sharelink'), world['a']['b_owner']['id'], AT))
    conn.commit()

    def reach():
        auth = lambda raw: {'Authorization': 'Bearer ' + raw}
        return {'page': world.client('b_owner').get('/projects/pb/tasks').status_code,
                'tasks': world.client('b_owner').get('/projects/pb/knowledge').status_code,
                'art': new_client(app).get('/api/v1/project', headers=auth(raw_art)).status_code,
                'arp': new_client(app).get('/api/v1/tasks?project=pb', headers=auth(raw_arp)).status_code,
                'share': new_client(app).get('/share/sharelink').status_code,
                'mcp': call(app, raw_mcp, 'list_tasks', project='pb')[0],
                'root': world.client('root').get('/projects/pb/tasks').status_code}
    assert reach() == {'page': 200, 'tasks': 200, 'art': 200, 'arp': 200, 'share': 200, 'mcp': False, 'root': 200}

    asked = world.post('root', '/admin/workspaces/bolt/disabled', disabled='1')               # asks first
    assert asked.status_code == 200 and workspaces.get_by_slug(conn, 'bolt')['disabled'] == 0
    assert world.post('root', '/admin/workspaces/bolt/disabled', disabled='1', confirm='1').status_code == 302
    assert audit.rows(conn, 'workspace.disable')[-1]['detail']['slug'] == 'bolt'
    assert reach() == {'page': 404, 'tasks': 404, 'art': 401, 'arp': 403, 'share': 404, 'mcp': True, 'root': 200}
    assert projects.visible_to(conn, world['a']['b_owner']) == []
    assert 'bolt' not in [w['slug'] for w in workspaces.workspaces_of(conn, world['a']['b_owner'])]
    with pytest.raises(projects.ProjectError):                                              # no new project in a disabled one
        projects.create(conn, 'pz', 'PZ', AT, REPO % 'pz', workspace_id=world['bolt']['id'])
    assert world.client('a_owner').get('/projects/pa/tasks').status_code == 200                    # others are unaffected

    assert world.post('root', '/admin/workspaces/bolt/disabled', disabled='0').status_code == 302      # enabling needs no confirm
    assert audit.rows(conn, 'workspace.enable')
    assert reach() == {'page': 200, 'tasks': 200, 'art': 200, 'arp': 200, 'share': 200, 'mcp': False, 'root': 200}


def test_a_cross_project_event_id_conflict_does_not_leak(world):
    conn, app = world['conn'], world['app']
    raw_a = tokens.create(conn, world['pa']['id'], ['ingest'], world['a']['a_owner']['id'], START)[0]
    raw_b = tokens.create(conn, world['pb']['id'], ['ingest'], world['a']['b_owner']['id'], START)[0]
    event = {'schema': 'event.v1', 'id': 'shared-id-1', 'time': '2026-11-23T09:00:00+00:00', 'run': 'r1', 'project': 'pb',
             'type': 'run_start', 'item': None, 'detail': {'secret': 'only-in-bolt'}, 'evidence_class': 'runner_observed'}

    def send(raw, body):
        return new_client(app).post('/api/v1/events', json=body, headers={'Authorization': 'Bearer ' + raw})
    assert send(raw_b, event).status_code in (200, 201, 202)
    clash = send(raw_a, dict(event, project='pa', detail={'other': 1}))
    other = send(raw_a, dict(event, project='pa', id='shared-id-1', detail={'secret': 'only-in-bolt'}))
    for resp in (clash, other):
        assert resp.status_code == 409
        assert 'only-in-bolt' not in resp.get_data(as_text=True) and 'pb' not in resp.get_data(as_text=True)
    assert clash.get_json() == other.get_json()                                             # the two cases look the same


# ---------- the pieces that go with it ----------

def test_a_notification_about_a_project_the_person_can_no_longer_reach_is_not_counted(world):
    conn = world['conn']
    a_dev = world['a']['a_dev']
    kind = notifications.KINDS[0]
    projects.add_member(conn, world['pb']['id'], a_dev['email'], 'developer', AT)           # a_dev joins bolt as well
    for key in ('pa', 'pb'):
        notifications.notify(conn, [a_dev['id']], world[key], kind, 'About ' + key, '/projects/%s' % key, key, START)
    conn.commit()
    assert notifications.unread_count(conn, a_dev['id']) == 2
    workspaces.remove_member(conn, world['bolt']['id'], a_dev['id'])
    assert notifications.unread_count(conn, a_dev['id']) == 1
    assert [n['project_slug'] for n in notifications.for_account(conn, a_dev['id'])] == ['pa']
    workspaces.add_member(conn, world['bolt']['id'], a_dev, 'member', AT)                   # a member again, but not of pb
    assert notifications.unread_count(conn, a_dev['id']) == 1


def test_a_delivery_manager_reaches_only_the_projects_of_their_departments_in_workspaces_they_belong_to(world):
    conn = world['conn']
    dm = person(conn, 'dm', role=accounts.DELIVERY_MANAGER)
    dept = org.save_department(conn, 'Delivery', AT)
    org.set_project_department(conn, world['pa']['id'], dept['id'])
    org.set_project_department(conn, world['pb']['id'], dept['id'])
    org.set_managers(conn, dept['id'], [dm['id']], AT)
    workspaces.add_member(conn, world['acme']['id'], dm, 'member', AT)
    world['pa'], world['pb'] = projects.get_by_slug(conn, 'pa'), projects.get_by_slug(conn, 'pb')
    assert projects.effective_role(conn, world['pa'], dm) == 'owner'
    assert projects.effective_role(conn, world['pb'], dm) is None                              # same department, not their workspace
    assert [p['slug'] for p in projects.visible_to(conn, dm)] == ['pa']
    assert world.client('dm').get('/projects/pb/tasks').status_code == 404
    assert world.client('dm').get('/projects/pa/tasks').status_code == 200


# ---------- workspace page actions ----------

def test_a_workspace_admin_adds_an_existing_account_and_a_new_email(world):
    conn = world['conn']
    resp = world.post('a_wsadmin', '/workspaces/acme/members', email='b_dev@example.com', role='member')
    assert resp.status_code == 302
    assert workspaces.member_role(conn, world['acme']['id'], world['a']['b_dev']['id']) == 'member'
    resp = world.post('a_wsadmin', '/workspaces/acme/members', email='Fresh@Example.com', role='admin')
    page = resp.get_data(as_text=True)
    assert resp.status_code == 200 and '/invite/' in page
    fresh = accounts.find_by_email(conn, 'fresh@example.com')
    assert workspaces.member_role(conn, world['acme']['id'], fresh['id']) == 'admin'
    assert workspaces.memberships(conn, fresh['id']) == {world['acme']['id']: 'admin'}         # not also in default
    link = re.search(r'/invite/[A-Za-z0-9_\-]+', page).group(0)
    for row in audit.rows(conn):
        assert link.rsplit('/', 1)[1] not in repr(row)                                          # the link is never audited
    assert 'workspace.member.add' in {r['action'] for r in audit.rows(conn)}
    again = world.post('a_wsadmin', '/workspaces/acme/members/%s/invite' % fresh['id'])
    assert again.status_code == 200 and '/invite/' in again.get_data(as_text=True)
    assert link not in again.get_data(as_text=True)
    assert world.client('a_wsadmin').get('/workspaces/acme').get_data(as_text=True).count('/invite/') == 0   # shown once only


def test_workspace_roles_and_the_owner_rule(world):
    conn = world['conn']
    ws = world['acme']
    owner = world['a']['a_owner']
    workspaces.set_member_role(conn, ws['id'], owner['id'], 'owner')
    dev = world['a']['a_dev']
    resp = world.post('a_wsadmin', '/workspaces/acme/members/%s/role' % dev['id'], role='admin')
    assert resp.status_code == 302 and workspaces.member_role(conn, ws['id'], dev['id']) == 'admin'
    assert audit.rows(conn, 'workspace.member.role')[-1]['detail']['to'] == 'admin'
    refused_resp = world.post('a_wsadmin', '/workspaces/acme/members/%s/role' % dev['id'], role='owner')       # admin gives owner: no
    assert refused_resp.status_code == 400 and workspaces.member_role(conn, ws['id'], dev['id']) == 'admin'
    assert world.post('a_wsadmin', '/workspaces/acme/members/%s/role' % owner['id'], role='member').status_code == 400
    assert world.post('root', '/workspaces/acme/members/%s/role' % dev['id'], role='owner').status_code == 302


def test_the_last_workspace_owner_or_admin_cannot_be_removed_or_demoted(world):
    conn = world['conn']
    ws, admin = world['acme'], world['a']['a_wsadmin']
    with pytest.raises(workspaces.WorkspaceError, match='last owner or admin'):
        workspaces.set_member_role(conn, ws['id'], admin['id'], 'member')
    with pytest.raises(workspaces.WorkspaceError, match='last owner or admin'):
        workspaces.remove_member(conn, ws['id'], admin['id'])
    assert workspaces.member_role(conn, ws['id'], admin['id']) == 'admin'
    resp = world.post('a_wsadmin', '/workspaces/acme/members/%s/remove' % admin['id'], confirm='1')
    assert resp.status_code == 400 and 'last owner or admin' in resp.get_data(as_text=True)
    other = world['a']['a_owner']
    workspaces.set_member_role(conn, ws['id'], other['id'], 'admin')
    workspaces.set_member_role(conn, ws['id'], admin['id'], 'member')                        # now two: one may go
    with pytest.raises(workspaces.WorkspaceError):
        workspaces.set_member_role(conn, ws['id'], other['id'], 'member')


def test_removing_a_workspace_member_takes_them_out_of_its_projects(world, monkeypatch):
    conn = world['conn']
    departures = []
    from central import knowledge_handover
    monkeypatch.setattr(knowledge_handover, 'departure', lambda db, account_id, moment, project_id=None, cause='disabled':
                        departures.append((account_id, project_id, cause)))
    dev = world['a']['a_dev']
    asked = world.post('a_wsadmin', '/workspaces/acme/members/%s/remove' % dev['id'])
    assert asked.status_code == 200 and workspaces.member_role(conn, world['acme']['id'], dev['id']) == 'member'    # asks first
    assert projects.member_role(conn, world['pa']['id'], dev['id']) == 'developer'
    resp = world.post('a_wsadmin', '/workspaces/acme/members/%s/remove' % dev['id'], confirm='1')
    assert resp.status_code == 302
    assert workspaces.member_role(conn, world['acme']['id'], dev['id']) is None
    assert projects.member_role(conn, world['pa']['id'], dev['id']) is None                   # no project role without the workspace
    assert world.client('a_dev').get('/projects/pa/tasks').status_code == 404
    row = audit.rows(conn, 'workspace.member.remove')[-1]['detail']
    assert row['email'] == 'a_dev@example.com' and row['projects'] == 1
    assert departures == [(dev['id'], world['pa']['id'], 'removed')]                          # what only they held waits for a holder
    assert world.post('a_wsadmin', '/workspaces/acme/members/%s/remove' % world['a']['b_owner']['id'],
                      confirm='1').status_code == 404                                           # a person of another workspace


def test_project_creation_takes_a_workspace_and_checks_who_may_use_it(world):
    conn = world['conn']
    resp = world.post('root', '/projects', repo_url=REPO % 'pc', workspace='bolt')
    assert resp.status_code == 302, resp.get_data(as_text=True)
    assert projects.get_by_slug(conn, 'pc')['workspace_id'] == world['bolt']['id']
    made = world.post('a_wsadmin', '/projects', repo_url=REPO % 'pd', workspace='acme')
    assert made.status_code == 302 and projects.get_by_slug(conn, 'pd')['workspace_id'] == world['acme']['id']
    assert audit.rows(conn, 'project.create')[-1]['detail']['workspace_id'] == world['acme']['id']
    foreign = world.post('a_wsadmin', '/projects', repo_url=REPO % 'pe', workspace='bolt')
    assert foreign.status_code in (400, 404) and projects.get_by_slug(conn, 'pe') is None
    plain = world.post('a_owner', '/projects', repo_url=REPO % 'pf', workspace='acme')
    assert plain.status_code in (400, 404) and projects.get_by_slug(conn, 'pf') is None
    page = world.client('root').get('/projects').get_data(as_text=True)
    assert 'name="workspace"' in page


def test_a_person_in_two_workspaces_sees_a_small_workspace_label(world):
    conn = world['conn']
    one = world.client('a_dev').get('/projects/pa/tasks').get_data(as_text=True)
    assert 'Acme' not in one                                                                  # one workspace: no label
    workspaces.add_member(conn, world['bolt']['id'], world['a']['a_dev'], 'member', AT)
    two = world.client('a_dev').get('/projects/pa/tasks').get_data(as_text=True)
    assert 'Acme' in two
    assert 'Acme' in world.client('a_dev').get('/projects').get_data(as_text=True)


def test_the_last_site_admin_rule_still_holds(world):
    conn = world['conn']
    root = world['a']['root']
    with pytest.raises(accounts.AccountError, match='last enabled admin'):
        accounts.set_disabled(conn, root['id'], True)
    assert accounts.is_enabled(accounts.get(conn, root['id']))


def test_the_last_project_owner_rule_still_holds(world):
    conn = world['conn']
    owner = world['a']['a_owner']
    with pytest.raises(projects.ProjectError, match='last owner'):
        projects.set_member_role(conn, world['pa']['id'], owner['id'], 'developer')
    with pytest.raises(projects.ProjectError, match='last owner'):
        projects.remove_member(conn, world['pa']['id'], owner['id'])
    assert projects.member_role(conn, world['pa']['id'], owner['id']) == 'owner'
