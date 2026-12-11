"""Central service: the shared frame (UX audit, PR 2). Signed in, `/` is My work; the top bar shows the decisions waiting
for you; every project page has the same header and tabs with counts; a project opens on its Overview; settings
(members, repository, machine tokens) live under Settings, and the old URLs redirect."""
import datetime
import re

from central import accounts, audit, projects, tasks

from .test_access import post
from .test_repo_url import AT, REPO, conn, world  # noqa: F401  (fixtures)
from .test_todos_browser import server  # noqa: F401  (fixture)

NOW = datetime.datetime.now(datetime.timezone.utc)


def owner(conn):
    return accounts.find_by_email(conn, 'owner@example.com')


def plan_waiting(world, conn, title='CSV export'):
    o = owner(conn)
    t = tasks.create(conn, world['alpha'], o, o, title, 'Users need it.', NOW)
    _, claim = tasks.take_next(conn, world['alpha'], o, 'alok/bhawish-claude-auto-runner', NOW)
    tasks.post_plan(conn, world['alpha'], t['number'], claim, '## Intent\nCSV.', '- [ ] **E1 x.**', NOW)
    return t


def test_home_is_now(world):
    resp = world['clients']['viewer'].get('/')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/now')


def test_top_bar_marks_the_page_and_counts_decisions(world, conn):
    plan_waiting(world, conn)
    page = world['clients']['owner'].get('/my').get_data(as_text=True)
    assert re.search(r'aria-current="page">.*?<span class="grow side-text">My work</span><span class="pill attention" title="decisions waiting for you">1</span>', page)
    assert 'data-updated>Updated just now' in page and 'Log out</span></button>' in page
    assert 'class="account-menu"' in page and 'owner@example.com' in page
    viewer = world['clients']['viewer'].get('/my').get_data(as_text=True)
    assert 'decisions waiting for you' not in viewer                 # viewers decide nothing
    assert '/admin/accounts' not in viewer and '/admin/accounts' in world['clients']['admin'].get('/my').get_data(as_text=True)


def tabs(html):
    return re.search(r'<nav class="tabs proj-tabs" aria-label="Project">(.*?)</nav>', html, re.S).group(1)


def current_tab(html):
    return re.search(r'aria-current="page">.*?</svg>(\w+)', tabs(html), re.S).group(1)


def test_every_project_page_has_the_head_and_the_tabs(world, conn):
    plan_waiting(world, conn)
    c = world['clients']['owner']
    board = c.get('/projects/alpha/tasks').get_data(as_text=True)
    assert '<h1>Alpha' in board and 'You are <strong>' not in board                 # roles: admins only
    admin_board = world['clients']['admin'].get('/projects/alpha/tasks').get_data(as_text=True)
    assert 'You are <strong>Admin</strong>' in admin_board
    assert 'href="/projects/alpha/tasks/new">' in board and 'New task</a>' in board
    assert 'head-actions' not in board and current_tab(board) == 'Board'
    for label in ('Board', 'Blockers', 'Runs', 'Knowledge', 'Report', 'Settings'):
        assert '</svg>%s' % label in tabs(board), label
    sections = {'/projects/alpha/runs': 'Runs', '/projects/alpha/blockers': 'Blockers',
                '/projects/alpha/knowledge': 'Knowledge', '/projects/alpha/report': 'Report',
                '/projects/alpha/settings/members': 'Settings', '/projects/alpha/settings/repository': 'Settings',
                '/projects/alpha/settings/tokens': 'Settings'}
    for url, tab in sections.items():
        html = c.get(url).get_data(as_text=True)
        assert current_tab(html) == tab, url
        assert '<h1>Alpha' in html and 'head-actions' not in html, url        # the tab names the section
    new = c.get('/projects/alpha/tasks/new').get_data(as_text=True)
    assert '<a href="/projects">Projects</a> / <a href="/projects/alpha/tasks">Alpha</a> /' in new
    assert '<h1>New task</h1>' in new and current_tab(new) == 'Board'
    task = c.get('/projects/alpha/tasks/1').get_data(as_text=True)
    assert '<a href="/projects/alpha/tasks">Alpha</a> / <a href="/projects/alpha/tasks">Board</a> /' in task
    assert current_tab(task) == 'Board' and '<h1>Alpha' not in task


def test_the_tabs_count_open_tasks_and_waiting_blockers(world, conn):
    plan_waiting(world, conn)
    page = world['clients']['viewer'].get('/projects/alpha/tasks').get_data(as_text=True)
    assert re.search(r'</svg>Board <span class="count">\d+</span>', tabs(page))
    assert '</svg>Blockers</a>' in tabs(page) and 'pill bad' not in tabs(page)       # nothing waits: no pill


def test_the_timesheet_tab_is_for_managers_only(world, conn):
    plan_waiting(world, conn)
    assert '</svg>Timesheet' in tabs(world['clients']['owner'].get('/projects/alpha/tasks').get_data(as_text=True))
    assert '</svg>Timesheet' not in tabs(world['clients']['viewer'].get('/projects/alpha/tasks').get_data(as_text=True))


def test_the_side_cookie_folds_the_sidebar_to_a_rail(world):
    c = world['clients']['viewer']
    page = c.get('/my').get_data(as_text=True)
    assert '<html lang="en" data-theme="light">' in page
    button = re.search(r'<button type="button" class="side-toggle"[^>]*>', page).group(0)
    assert 'aria-controls="side"' in button and 'aria-expanded="true"' in button and ' hidden' in button
    assert '<nav class="side" id="side"' in page and 'data-side-backdrop hidden' in page
    for value, rail in (('rail', True), ('full', False), ('RAIL', False), ('', False)):
        c.set_cookie('side', value)
        page = c.get('/my').get_data(as_text=True)
        assert ('class="side-rail"' in page) is rail, value
        assert ('aria-expanded="false"' in page) is rail, value
    c.delete_cookie('side')


def test_the_project_address_opens_its_board(world):
    resp = world['clients']['viewer'].get('/projects/alpha')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/projects/alpha/tasks')


def test_settings_pages_and_old_urls(world, conn):
    c = world['clients']['owner']
    assert REPO in c.get('/projects/alpha/settings/repository').get_data(as_text=True)
    assert 'Change repository URL' in c.get('/projects/alpha/settings/repository').get_data(as_text=True)
    assert 'Change repository URL' not in world['clients']['viewer'].get('/projects/alpha/settings/repository').get_data(as_text=True)
    old = world['clients']['manager'].get('/projects/alpha/tokens')
    assert old.status_code == 301 and old.headers['Location'].endswith('/projects/alpha/settings/tokens')
    assert world['clients']['viewer'].get('/projects/alpha/settings/tokens').status_code == 404
    resp = post(c, '/projects/alpha/repo', repo_url='https://github.com/example/alpha2.git')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/projects/alpha/settings/repository')


def test_projects_list_is_cards_with_what_waits(world, conn):
    plan_waiting(world, conn)
    page = world['clients']['owner'].get('/projects').get_data(as_text=True)
    assert 'class="project-card" href="/projects/alpha/tasks"' in page and '1 plan to approve' in page


def test_strangers_still_get_404_everywhere(world, conn):
    accounts.create(conn, 'nobody@example.com', 'violet-anchor-58-tide')
    from .test_access import signed_in
    stranger = signed_in(world['clients']['owner'].application, 'nobody@example.com')
    for url in ('/projects/alpha', '/projects/alpha/settings/members', '/projects/alpha/settings/repository'):
        assert stranger.get(url).status_code == 404, url


def test_projects_list_puts_the_ones_needing_you_first(world, conn):
    plan_waiting(world, conn)
    page = world['clients']['owner'].get('/projects').get_data(as_text=True)
    first = page.index('class="project-card"')
    assert 'aria-label="Waits for you"' in page[first:first + 700]


def test_settings_and_admin_pages_have_their_section_tabs(world):
    owner = world['clients']['owner'].get('/account').get_data(as_text=True)
    assert 'aria-label="Settings section"' in owner and 'aria-label="Admin section"' not in owner
    admin = world['clients']['admin'].get('/admin/accounts').get_data(as_text=True)
    assert 'aria-label="Admin section"' in admin and '>Notification log</a>' in admin


def sidebar(page):
    i = page.index('<nav class="side"')
    return page[i:page.index('</nav>', i)]


def test_the_sidebar_lists_each_project_once_with_its_marker(world, conn):
    from central import projects as _p
    beta = _p.create(conn, 'beta', 'Beta', AT, 'https://github.com/example/beta.git')
    _p.add_member(conn, beta['id'], 'owner@example.com', 'owner', AT)
    plan_waiting(world, conn)
    conn.commit()
    side = sidebar(world['clients']['owner'].get('/my').get_data(as_text=True))
    assert side.count('href="/projects/alpha/tasks"') == 1 and side.count('href="/projects/beta/tasks"') == 1
    assert '/my?project=' not in side                                                   # no second list of the same
    alpha = side[side.index('href="/projects/alpha/tasks"'):]
    assert 'aria-label="Waits for you"' in alpha[:alpha.index('</a>')]                 # alpha has a plan for the owner
    beta_link = side[side.index('href="/projects/beta/tasks"'):]
    assert '<svg' not in beta_link[:beta_link.index('</a>')]                           # nothing in beta
    legend = side[side.index('class="legend"'):]
    assert 'waits for you' in legend and 'running' not in legend and 'blocked' not in legend   # only markers in use


def test_the_sidebar_order_stays_put_when_a_project_is_opened(world, conn):
    from central import projects as _p
    for slug, name in (('beta', 'Beta'), ('gamma', 'Gamma')):
        _p.add_member(conn, _p.create(conn, slug, name, AT, 'https://github.com/example/%s.git' % slug)['id'],
                      'owner@example.com', 'owner', AT)
    conn.commit()
    owner = world['clients']['owner']
    for path in ('/my', '/projects/gamma/tasks', '/projects/beta/tasks'):
        side = sidebar(owner.get(path).get_data(as_text=True))
        order = [side.index('href="/projects/%s/tasks"' % s) for s in ('alpha', 'beta', 'gamma')]
        assert order == sorted(order), path                                            # by name, wherever you are
    side = sidebar(owner.get('/projects/gamma/tasks').get_data(as_text=True))
    gamma = side[side.index('href="/projects/gamma/tasks"'):]
    assert 'aria-current="page"' in gamma[:gamma.index('>')]


def test_my_work_filters_by_project_on_the_page(world, conn):
    from central import projects as _p
    beta = _p.create(conn, 'beta', 'Beta', AT, 'https://github.com/example/beta.git')
    _p.add_member(conn, beta['id'], 'owner@example.com', 'owner', AT)
    conn.commit()
    page = world['clients']['owner'].get('/my').get_data(as_text=True)
    chips = page[page.index('<nav class="filter-chips"'):]
    chips = chips[:chips.index('</nav>')]
    assert 'href="/my?project=alpha"' in chips and 'href="/my?project=beta"' in chips and 'All projects' in chips
    page = world['clients']['owner'].get('/my?project=beta').get_data(as_text=True)
    assert 'href="/my?project=beta" aria-current="page"' in page and 'In Beta.' in page
    single = world['clients']['viewer'].get('/my').get_data(as_text=True)
    assert '/my?project=' not in single                                                # one project: no filters


def test_the_open_project_is_shown_even_beyond_the_sidebar_limit(world, conn, monkeypatch):
    from central import projects as _p, shell
    monkeypatch.setattr(shell, 'SIDE_PROJECTS', 2)
    for slug, name in (('beta', 'Beta'), ('gamma', 'Gamma')):
        _p.add_member(conn, _p.create(conn, slug, name, AT, 'https://github.com/example/%s.git' % slug)['id'],
                      'owner@example.com', 'owner', AT)
    conn.commit()
    side = sidebar(world['clients']['owner'].get('/projects/gamma/tasks').get_data(as_text=True))
    assert 'href="/projects/gamma/tasks"' in side and 'See all 3 projects' in side


def test_projects_search_and_device_page_without_sidebar(world, conn):
    from central import projects as _p
    _p.create(conn, 'beta', 'Beta', AT, 'https://github.com/example/beta.git')
    conn.commit()
    admin = world['clients']['admin']
    page = admin.get('/projects?q=alp').get_data(as_text=True)
    assert 'class="project-card" href="/projects/alpha/tasks"' in page and 'class="project-card" href="/projects/beta/tasks"' not in page
    assert 'data-open="create"' in page and 'id="create"' in page
    assert 'No project matches' in admin.get('/projects?q=zzz').get_data(as_text=True)
    assert '<nav class="side"' not in admin.get('/device').get_data(as_text=True)
    assert '<nav class="side"' in admin.get('/my').get_data(as_text=True)


def test_the_menu_button_folds_the_sidebar_and_opens_the_phone_drawer(server):
    """In Chromium (tests/central/browser/side_toggle.js): rail and reload on a wide screen, drawer and Esc on a phone."""
    import json
    import os
    import shutil
    import subprocess
    import pytest
    from .test_repo_url import PW
    if not shutil.which('node'):
        pytest.skip('no Node')
    script = os.path.join(os.path.dirname(__file__), 'browser', 'side_toggle.js')
    run = subprocess.run(['node', script, server, 'owner@example.com', PW], capture_output=True, text=True, timeout=120)
    if run.returncode == 3:
        pytest.skip(run.stdout.strip())
    result = json.loads(run.stdout.strip().splitlines()[-1])
    assert result.get('ok'), result.get('error') or run.stderr[-2000:]
