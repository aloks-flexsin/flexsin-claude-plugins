"""Central service: the organisation (org.py): departments with Delivery Managers, designations, the Project Manager
label, and roles kept internal (only admins see them; people see designations)."""
from central import accounts, audit, db, org, projects, tasks

from .test_access import post, signed_in
from .test_mcp import acct, ok, refused, token
from .test_repo_url import PW, conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

AT = '2026-10-31T09:00:00Z'
MS_REPO = 'https://github.com/example/ms-portal.git'


def org_world(team, conn, app):
    """Departments Microsoft (with alpha) and Odoo (with beta), a Delivery Manager for Microsoft, designations, and a
    stranger who is in no project."""
    team['beta'] = projects.create(conn, 'beta', 'Beta', AT, 'https://github.com/example/beta.git')
    accounts.create(conn, 'stranger@example.com', PW)
    ms = org.save_department(conn, 'Microsoft', AT)
    odoo = org.save_department(conn, 'Odoo', AT)
    org.set_project_department(conn, team['alpha']['id'], ms['id'])
    org.set_project_department(conn, team['beta']['id'], odoo['id'])
    dm = accounts.create(conn, 'dm@example.com', PW, role=accounts.DELIVERY_MANAGER)
    org.set_managers(conn, ms['id'], [dm['id']], AT)
    sde = org.save_designation(conn, 'SDE', AT)
    org.set_designation(conn, acct(conn, 'dev')['id'], sde['id'])
    team['clients']['dm'] = signed_in(app, 'dm@example.com')
    return {'ms': ms, 'odoo': odoo, 'dm': dm, 'sde': sde}


def page(client, path):
    resp = client.get(path)
    return resp.status_code, resp.get_data(as_text=True)


# ---------- Delivery Managers see and manage only their departments ----------

def test_a_delivery_manager_sees_only_the_projects_of_their_departments(team, conn, app):
    o = org_world(team, conn, app)
    dm = team['clients']['dm']
    assert [p['slug'] for p in projects.visible_to(conn, o['dm'])] == ['alpha']
    assert projects.effective_role(conn, projects.get_by_slug(conn, 'alpha'), o['dm']) == 'owner'   # acts as PM
    assert projects.effective_role(conn, projects.get_by_slug(conn, 'beta'), o['dm']) is None
    assert page(dm, '/projects/alpha/settings/members')[0] == 200
    assert page(dm, '/projects/beta/settings/members')[0] == 404                      # Odoo stays hidden
    assert page(dm, '/projects/beta/tasks')[0] == 404
    status, listing = page(dm, '/projects')
    assert 'Alpha' in listing and 'Beta' not in listing
    # a project moved out of the department is no longer theirs
    org.set_project_department(conn, team['alpha']['id'], None)
    assert projects.visible_to(conn, o['dm']) == [] and page(dm, '/projects/alpha/tasks')[0] == 404


def test_a_delivery_manager_adds_members_and_creates_projects_only_in_their_departments(team, conn, app):
    o = org_world(team, conn, app)
    dm = team['clients']['dm']
    resp = post(dm, '/projects/alpha/members', email='stranger@example.com', role='developer')
    assert resp.status_code in (200, 302)
    assert projects.member_role(conn, team['alpha']['id'], acct(conn, 'stranger')['id']) == 'developer'
    assert 'Create a project' in page(dm, '/projects')[1]
    refused_page = post(dm, '/projects', repo_url=MS_REPO, department_id=o['odoo']['id'])
    assert refused_page.status_code == 400 and projects.get_by_slug(conn, 'ms-portal') is None
    assert post(dm, '/projects', repo_url=MS_REPO).status_code == 400                     # no department: refused
    created = post(dm, '/projects', repo_url=MS_REPO, department_id=o['ms']['id'])
    assert created.status_code == 302
    new = projects.get_by_slug(conn, 'ms-portal')
    assert new['department_id'] == o['ms']['id']
    assert audit.rows(conn, 'project.create')[-1]['detail']['department_id'] == o['ms']['id']


def test_only_admins_and_delivery_managers_create_projects(team, conn, app):
    org_world(team, conn, app)
    for who in ('owner', 'manager', 'dev'):
        assert 'Create a project' not in page(team['clients'][who], '/projects')[1]
        assert post(team['clients'][who], '/projects', repo_url=MS_REPO).status_code == 404
    assert post(team['clients']['admin'], '/projects', repo_url=MS_REPO).status_code == 302      # admins: no department
    assert projects.get_by_slug(conn, 'ms-portal')['department_id'] is None


def test_moving_a_project_between_departments(team, conn, app):
    o = org_world(team, conn, app)
    third = org.save_department(conn, 'Open source', AT)
    org.set_managers(conn, third['id'], [o['dm']['id']], AT)
    dm, owner = team['clients']['dm'], team['clients']['owner']
    assert post(owner, '/projects/alpha/department', department_id=third['id']).status_code == 404   # a PM cannot
    assert post(dm, '/projects/alpha/department', department_id=o['odoo']['id']).status_code == 404  # not theirs
    assert post(dm, '/projects/alpha/department', department_id='').status_code == 404              # admins only
    assert post(dm, '/projects/alpha/department', department_id=third['id']).status_code == 302
    assert projects.get_by_slug(conn, 'alpha')['department_id'] == third['id']
    assert audit.rows(conn, 'project.department')[-1]['detail'] == {'from': o['ms']['id'], 'to': third['id']}
    assert post(team['clients']['admin'], '/projects/alpha/department', department_id='').status_code == 302
    assert projects.get_by_slug(conn, 'alpha')['department_id'] is None


# ---------- the admin's Organisation page ----------

def test_admins_keep_departments_designations_and_delivery_managers(team, conn, app):
    o = org_world(team, conn, app)
    admin = team['clients']['admin']
    status, text = page(admin, '/admin/org')
    assert status == 200 and 'Microsoft' in text and 'SDE' in text and 'value="%s" checked' % o['dm']['id'] in text
    for who in ('owner', 'dm', 'dev'):
        assert page(team['clients'][who], '/admin/org')[0] == 404
        assert post(team['clients'][who], '/admin/org/departments', name='Sneaky').status_code == 404
    assert post(admin, '/admin/org/departments', name='Open source').status_code == 302
    assert post(admin, '/admin/org/departments', name='microsoft').status_code == 400              # names are unique
    assert post(admin, '/admin/org/departments', name='MS', department_id=o['ms']['id']).status_code == 302
    assert org.department(conn, o['ms']['id'])['name'] == 'MS'
    assert post(admin, '/admin/org/designations', name='Intern').status_code == 302
    assert [d['name'] for d in org.designations(conn)] == ['Intern', 'SDE']
    # only Delivery Manager accounts manage a department
    assert post(admin, '/admin/org/departments/%s/managers' % o['odoo']['id'],
                account_id=acct(conn, 'owner')['id']).status_code == 400
    assert post(admin, '/admin/org/departments/%s/managers' % o['odoo']['id'], account_id=o['dm']['id']).status_code == 302
    assert org.managed_departments(conn, o['dm']) == {o['ms']['id'], o['odoo']['id']}
    assert post(admin, '/admin/org/departments/%s/managers' % o['ms']['id']).status_code == 302   # none ticked
    assert org.managed_departments(conn, o['dm']) == {o['odoo']['id']}
    assert {r['action'] for r in audit.rows(conn)} >= {'department.save', 'designation.save', 'department.managers',
                                                      'department.managers.refused'}


def test_admins_give_designations_and_the_delivery_manager_role(team, conn, app):
    o = org_world(team, conn, app)
    admin = team['clients']['admin']
    viewer = acct(conn, 'viewer')
    assert post(admin, '/admin/accounts/%s/designation' % viewer['id'], designation_id=o['sde']['id']).status_code == 302
    assert org.designation_of(conn, viewer['id']) == 'SDE'
    assert audit.rows(conn, 'account.designation')[-1]['detail']['to'] == 'SDE'
    assert post(admin, '/admin/accounts/%s/designation' % viewer['id'], designation_id='').status_code == 302
    assert org.designation_of(conn, viewer['id']) is None
    assert post(admin, '/admin/accounts/%s/designation' % viewer['id'], designation_id='nope').status_code == 400
    assert post(team['clients']['owner'], '/admin/accounts/%s/designation' % viewer['id'],
                designation_id=o['sde']['id']).status_code == 404
    assert post(admin, '/admin/accounts/%s/role' % viewer['id'], role='delivery_manager').status_code == 302
    assert accounts.get(conn, viewer['id'])['role'] == 'delivery_manager'
    assert 'Delivery Manager' in page(admin, '/admin/accounts')[1]


# ---------- roles stay internal ----------

def test_people_see_designations_and_only_admins_see_roles(team, conn, app):
    org_world(team, conn, app)
    dev_page = page(team['clients']['dev'], '/projects/alpha/settings/members')[1]
    assert 'SDE' in dev_page
    for word in ('Project Manager', 'role-list', '<option value="viewer"', '>owner<', '>developer<', '>viewer<'):
        assert word not in dev_page, word
    board = page(team['clients']['dev'], '/projects/alpha/tasks')[1]
    assert 'You are <strong>' not in board and 'SDE' in board                # their own designation instead
    assert '>developer<' not in page(team['clients']['dev'], '/projects')[1]
    assert 'SDE' in page(team['clients']['dev'], '/account')[1]
    for who in ('owner', 'dm'):                                              # Project and Delivery Managers too
        pm_page = page(team['clients'][who], '/projects/alpha/settings/members')[1]
        assert 'Invite people' in pm_page and 'SDE' in pm_page, who
        for word in ('Project Manager', 'role-list', 'role-form', 'name="role"', '<option value="viewer"'):
            assert word not in pm_page, (who, word)
    admin_page = page(team['clients']['admin'], '/projects/alpha/settings/members')[1]
    assert 'role-list' in admin_page and 'name="role"' in admin_page
    assert 'You are <strong>Admin</strong>' in page(team['clients']['admin'], '/projects/alpha/tasks')[1]


def test_a_project_manager_adds_people_without_a_role_and_only_admins_change_roles(team, conn, app):
    org_world(team, conn, app)
    owner, alpha = team['clients']['owner'], team['alpha']['id']
    resp = post(owner, '/projects/alpha/members', email='stranger@example.com', role='owner')
    assert resp.status_code in (200, 302)
    stranger = acct(conn, 'stranger')['id']
    assert projects.member_role(conn, alpha, stranger) == 'developer'           # a posted role is ignored
    assert post(owner, '/projects/alpha/members/%s/role' % stranger, role='manager').status_code == 404
    assert post(team['clients']['dm'], '/projects/alpha/members/%s/role' % stranger, role='manager').status_code == 404
    assert projects.member_role(conn, alpha, stranger) == 'developer'
    assert post(team['clients']['admin'], '/projects/alpha/members/%s/role' % stranger, role='manager').status_code == 302
    assert projects.member_role(conn, alpha, stranger) == 'manager'
    # over MCP the same: no roles for the Project Manager, set_member_role is an admin tool
    raw = token(conn, 'owner')
    assert all('role' not in m for m in ok(app, raw, 'list_members', project='alpha')['members'])
    assert 'only site admins' in refused(app, raw, 'add_member', project='alpha', email='viewer2@example.com', role='owner')
    added = ok(app, raw, 'add_member', project='alpha', email='viewer2@example.com')
    assert 'role' not in added and projects.member_role(conn, alpha, acct(conn, 'viewer2')['id']) == 'developer'
    assert 'only site admins' in refused(app, raw, 'set_member_role', project='alpha', email='viewer2@example.com',
                                         role='owner')
    admin = token(conn, 'admin')
    listed = ok(app, admin, 'list_members', project='alpha')
    assert listed['roles']['owner'] == 'Project Manager' and any(m.get('role') == 'Developer' for m in listed['members'])


def test_mcp_hides_roles_and_keeps_the_organisation_for_admins(team, conn, app):
    o = org_world(team, conn, app)
    who = ok(app, token(conn, 'dev'), 'whoami')
    assert who['site_role'] is None and who['designation'] == 'SDE' and who['can_create_projects'] is False
    assert ok(app, token(conn, 'admin'), 'whoami')['site_role'] == 'admin'
    dm_raw = token(conn, 'dm')
    assert ok(app, dm_raw, 'whoami')['can_create_projects'] is True
    listed = ok(app, dm_raw, 'list_projects')['projects']
    assert [p['slug'] for p in listed] == ['alpha'] and listed[0]['can_manage_members'] is True and 'role' not in listed[0]
    assert 'choose one of your departments' in refused(app, dm_raw, 'create_project', slug='ms-portal', name='Portal',
                                                       repo_url=MS_REPO, department='Odoo')
    made = ok(app, dm_raw, 'create_project', slug='ms-portal', name='Portal', repo_url=MS_REPO, department='Microsoft')
    assert made['slug'] == 'ms-portal' and projects.get_by_slug(conn, 'ms-portal')['department_id'] == o['ms']['id']
    assert 'only site admins' in refused(app, token(conn, 'owner'), 'create_project', slug='x', name='X', repo_url=MS_REPO)
    members = ok(app, token(conn, 'dev'), 'list_members', project='alpha')['members']
    assert {m['email']: m.get('designation') for m in members}['dev@example.com'] == 'SDE'
    assert all('role' not in m for m in members)
    # the organisation tools are for admins
    admin = token(conn, 'admin')
    assert 'only site admins' in refused(app, dm_raw, 'list_org')
    ok(app, admin, 'save_designation', name='Intern')
    ok(app, admin, 'set_account_designation', email='viewer@example.com', designation='Intern')
    assert org.designation_of(conn, acct(conn, 'viewer')['id']) == 'Intern'
    ok(app, admin, 'save_department', name='Open source')
    ok(app, admin, 'set_department_managers', department='Open source', emails=['dm@example.com'])
    shown = ok(app, admin, 'list_org')
    assert {d['name']: d['delivery_managers'] for d in shown['departments']}['Open source'] == ['dm@example.com']
    assert {d['name']: d['people'] for d in shown['designations']} == {'Intern': 1, 'SDE': 1}
    moved = ok(app, dm_raw, 'set_project_department', project='alpha', department='Open source')
    assert moved['department'] == 'Open source'
    assert 'only site admins' in refused(app, token(conn, 'owner'), 'set_project_department', project='alpha',
                                         department='Microsoft')


def test_init_db_adds_the_organisation_to_an_older_database(db_url):
    old = db.connect(db_url)
    old.execute("CREATE TABLE account (id VARCHAR(64) PRIMARY KEY, email VARCHAR(320) NOT NULL UNIQUE, "
                "password_hash VARCHAR(512) NOT NULL, role VARCHAR(16) NOT NULL DEFAULT 'user', disabled INTEGER NOT "
                "NULL DEFAULT 0, failed_count INTEGER NOT NULL DEFAULT 0, locked_until VARCHAR(32), created_at "
                "VARCHAR(32) NOT NULL)")
    old.commit()
    old.close()
    added = db.init_db(db_url)
    assert 'account.designation_id' in added
    c = db.connect(db_url)
    for table in ('department', 'designation', 'department_manager'):
        assert c.columns(table)
    c.close()


def test_pages_keep_working_before_init_db_adds_the_organisation(team, conn):
    conn.execute("DROP TABLE department_manager")
    conn.execute("DROP TABLE designation")
    conn.commit()
    assert org.managed_departments(conn, acct(conn, 'owner')) == set() and org.designations(conn) == []
    assert page(team['clients']['dev'], '/projects/alpha/settings/members')[0] == 200
    assert page(team['clients']['admin'], '/admin/accounts')[0] == 200


def test_project_and_delivery_managers_and_admins_add_tasks_for_members(team, conn, app):
    org_world(team, conn, app)
    dev = acct(conn, 'dev')
    for who in ('owner', 'dm', 'admin'):
        form = page(team['clients'][who], '/projects/alpha/tasks/new')[1]
        assert '<option value="%s"' % dev['id'] in form, who
        assert ('SDE' in form) and (('Developer' in form) == (who == 'admin')), who   # designation; roles for admins
        resp = post(team['clients'][who], '/projects/alpha/tasks', title='For dev by ' + who, assignee=dev['id'])
        assert resp.status_code == 302, who
    assert sum(1 for t in tasks.for_project(conn, team['alpha']['id']) if t['assignee_id'] == dev['id']) == 3
    # a manager (or a developer) still adds tasks only for themselves or the pool
    for who in ('manager', 'dev'):
        assert '<option value="%s"' % acct(conn, 'viewer')['id'] not in page(team['clients'][who], '/projects/alpha/tasks/new')[1]
    resp = post(team['clients']['manager'], '/projects/alpha/tasks', title='Not mine to give', assignee=dev['id'])
    assert resp.status_code == 403 and 'only a Project Manager' in resp.get_data(as_text=True)


def test_add_task_over_mcp_takes_an_assignee_for_managers_of_the_project(team, conn, app):
    org_world(team, conn, app)
    alpha = team['alpha']['id']
    for who in ('owner', 'dm', 'admin'):
        out = ok(app, token(conn, who), 'add_task', project='alpha', title='For dev by ' + who, assignee='dev@example.com')
        assert out['assignee'] == 'dev@example.com', who
        assert tasks.get(conn, alpha, out['number'])['assignee_id'] == acct(conn, 'dev')['id']
    assert ok(app, token(conn, 'owner'), 'add_task', project='alpha', title='Anyone', assignee='pool')['assignee'] == 'pool'
    assert ok(app, token(conn, 'dev'), 'add_task', project='alpha', title='Mine')['assignee'] == 'dev@example.com'
    assert 'only a Project Manager' in refused(app, token(conn, 'manager'), 'add_task', project='alpha', title='No',
                                               assignee='dev@example.com')
    assert 'not a member' in refused(app, token(conn, 'owner'), 'add_task', project='alpha', title='No',
                                     assignee='stranger@example.com')
    assert 'not a developer or above' in refused(app, token(conn, 'owner'), 'add_task', project='alpha', title='No',
                                                 assignee='viewer@example.com')
