"""Central tasks' planning fields (taskplan.py, central task T-55): due dates, labels, estimates, filters, quick add, each
person's load, and the board's side panel markup."""
import datetime
import json

import pytest

from central import accounts, audit, mywork, projects, taskplan, tasks, todos

from .test_access import post
from .test_mcp import acct, ok, refused, token
from .test_repo_url import PW, conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

TODAY = START.date()
BOARD = '/projects/alpha/tasks'


def day(n):
    return (TODAY + datetime.timedelta(days=n)).isoformat()


def add(conn, team, title, who='dev', **kw):
    a = acct(conn, who)
    return tasks.create(conn, team['alpha'], a, a, title, kw.pop('description', ''), START, **kw)


def fresh(conn, team, n):
    conn.rollback()
    return tasks.get(conn, team['alpha']['id'], n)


def text(client, path):
    resp = client.get(path)
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def part(page, start, end):
    return page[page.index(start):page.index(end, page.index(start))]


def titles(page):
    """The titles on the board, in order, without the panels below it."""
    import re
    return re.findall(r'data-task-open="\d+">([^<]+)<', page)


# ---------- the fields ----------

def test_add_on_the_form_and_edit(team, conn, clock):
    dev = team['clients']['dev']
    post(dev, BOARD, title='Export the orders table', due_on=day(1), labels='Bug, #Front-end bug', est='1h30m', priority='2')
    row = fresh(conn, team, 1)
    assert taskplan.of(row) == {'priority': 2, 'due_on': day(1), 'labels': ['bug', 'front-end'], 'est_minutes': 90}
    page = text(dev, BOARD + '/1')
    assert 'Due Tomorrow' in page and '1 h 30 min' in page and '#front-end' in page
    post(dev, BOARD + '/1/edit', title=row['title'], description='', due_on='', labels='ops', est='', priority='')
    assert taskplan.of(fresh(conn, team, 1)) == {'priority': None, 'due_on': None, 'labels': ['ops'], 'est_minutes': None}
    detail = audit.rows(conn, 'task.edit')[-1]['detail']
    assert detail['fields'] == ['priority', 'due_on', 'labels', 'est_minutes'] and detail['from']['labels'] == ['bug', 'front-end']
    assert 'edited the priority and due date and labels and estimate' in text(dev, BOARD + '/1')


@pytest.mark.parametrize('bad', [{'due_on': '31/12/2026'}, {'due_on': '2026-02-30'}, {'labels': 'a!b'}, {'est': 'soon'},
                                 {'priority': 'x'}, {'labels': ' '.join('l%d' % i for i in range(11))}])
def test_bad_values_are_refused_and_nothing_is_added(team, conn, clock, bad):
    resp = post(team['clients']['dev'], BOARD, title='Export the orders table', **bad)
    assert resp.status_code == 400 and 'to-do has' not in resp.get_data(as_text=True).split('role="alert"')[1][:200]
    conn.rollback()
    assert tasks.for_project(conn, team['alpha']['id']) == []


def test_an_edit_that_leaves_a_field_out_keeps_it(team, conn, clock):
    add(conn, team, 'Export the orders table', due_on=day(3), labels=['bug'], est='2', priority=1)
    post(team['clients']['dev'], BOARD + '/1/edit', title='Export every orders table')
    assert taskplan.of(fresh(conn, team, 1)) == {'priority': 1, 'due_on': day(3), 'labels': ['bug'], 'est_minutes': 120}


def test_a_viewer_cannot_change_them(team, conn, clock):
    add(conn, team, 'Export the orders table')
    assert post(team['clients']['viewer'], BOARD + '/1/edit', due_on=day(1)).status_code == 404
    assert fresh(conn, team, 1)['due_on'] is None


def test_before_init_db_the_pages_and_plain_tasks_still_work(team, conn, clock):
    for column in ('due_on', 'labels', 'est_minutes'):
        conn.execute('ALTER TABLE project_task DROP COLUMN %s' % column)
    conn.commit()
    dev = team['clients']['dev']
    assert post(dev, BOARD, title='Export the orders table').status_code == 302
    for path in (BOARD, BOARD + '?view=list&sort=due&due=week', BOARD + '/1', '/my'):
        text(dev, path)
    assert post(dev, BOARD + '/1/edit', title='Export every table', priority='1').status_code == 302
    assert post(dev, BOARD, title='Export the invoices', due_on=day(1)).status_code == 503      # says init-db is needed


# ---------- due ----------

def test_due_today_and_overdue_are_at_the_top_of_my_work(team, conn, clock):
    add(conn, team, 'Late work here', due_on=day(-1))
    add(conn, team, 'Work for today', due_on=day(0))
    add(conn, team, 'Work for tomorrow', due_on=day(1))
    add(conn, team, 'Somebody elses work', who='owner', due_on=day(-1))
    done = add(conn, team, 'Finished late work', due_on=day(-1))
    tasks.mark_done(conn, team['alpha'], done, None, START)
    conn.commit()
    got = mywork.collect(conn, acct(conn, 'dev'), START)
    assert [t['title'] for t in got['due']] == ['Late work here', 'Work for today']
    page = text(team['clients']['dev'], '/my')
    assert 'Tasks due <span class="pill attention">2<' in page and page.index('Tasks due') < page.index('In progress')
    assert 'Tasks due' not in text(team['clients']['viewer'], '/my')


def test_today_is_the_viewers(team, conn, clock):
    add(conn, team, 'Work for today', due_on=day(0))
    dev = team['clients']['dev']
    assert 'Tasks due' in text(dev, '/my')
    dev.set_cookie('tz_offset', '-600')                                # still yesterday in Hawaii
    assert 'Tasks due' not in text(dev, '/my')
    dev.set_cookie('tz_offset', 'nonsense')
    assert 'Tasks due' in text(dev, '/my')


# ---------- filters and sort ----------

def filled(conn, team):
    add(conn, team, 'Alpha one task', priority=3, labels=['bug'], due_on=day(5), description='About invoices')
    add(conn, team, 'Bravo two task', priority=1, labels=['ops'], due_on=day(-1))
    add(conn, team, 'Charlie three task', labels=['bug', 'ops'], due_on=day(0))
    add(conn, team, 'Delta four task', who='owner')


@pytest.mark.parametrize('view', ['board', 'list'])
@pytest.mark.parametrize('query,want', [
    ('q=INVOICES', ['Alpha']), ('q=bravo', ['Bravo']), ('priority=1', ['Bravo']), ('label=bug&sort=due', ['Charlie', 'Alpha']),
    ('label=%23ops&sort=priority', ['Bravo', 'Charlie']), ('due=overdue', ['Bravo']), ('due=today&sort=due', ['Bravo', 'Charlie']),
    ('due=week&sort=due', ['Bravo', 'Charlie', 'Alpha']), ('mine=1&sort=priority', ['Bravo', 'Alpha', 'Charlie']),
    ('sort=priority', ['Bravo', 'Alpha', 'Charlie', 'Delta']), ('sort=due', ['Bravo', 'Charlie', 'Alpha', 'Delta']),
    ('label=bug&priority=1', []), ('due=never&sort=never&priority=', ['Delta', 'Charlie', 'Bravo', 'Alpha'])])
def test_filter_and_sort(team, conn, clock, view, query, want):
    filled(conn, team)
    got = [t.split()[0] for t in titles(text(team['clients']['dev'], '%s?view=%s&state=open&%s' % (BOARD, view, query)))]
    assert (sorted(got) == sorted(want)) if 'sort' not in query or 'never' in query else (got == want)


def test_filters_are_kept_between_views_and_shown_on_cards(team, conn, clock):
    filled(conn, team)
    page = text(team['clients']['dev'], BOARD + '?view=board&label=bug&sort=due')
    toggle = part(page, 'aria-label="Task view"', '</nav>')
    assert toggle.count('label=bug') == 2 and toggle.count('sort=due') == 2
    card = part(page, 'data-task="1"', '</div>\n</div>')
    assert 'title="Priority 3"' in card and '#i-pri-medium' in card
    assert '<option value="bug" selected>' in page and '<option value="1">P1</option>' in page


# ---------- quick add ----------

def test_quick_add(team, conn, clock):
    dev = team['clients']['dev']
    resp = post(dev, BOARD + '/quick', text='Fix the login page tomorrow !1 #bug ~2h', next=BOARD + '?view=list')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('?view=list')
    row = fresh(conn, team, 1)
    assert row['title'] == 'Fix the login page' and row['assignee_email'] == 'dev@example.com' and row['status'] == 'open'
    assert taskplan.of(row) == {'priority': 1, 'due_on': day(1), 'labels': ['bug'], 'est_minutes': 120}
    assert audit.rows(conn, 'task.create')[-1]['detail'] == {'number': 1, 'assignee': 'dev@example.com'}


def test_quick_add_keeps_what_a_task_has_no_field_for_in_the_title(team, conn, clock):
    title, got = taskplan.quick('Send @ravi the report every day at 3pm !2', START, 0)
    assert title == 'Send @ravi the report every day at 3pm'
    assert got == {'priority': 2, 'due_on': None, 'labels': [], 'est': None}


def test_quick_add_for_someone_else_the_pool_and_a_refusal(team, conn, clock):
    dev_id = acct(conn, 'dev')['id']
    post(team['clients']['owner'], BOARD + '/quick', text='Fix the login page', assignee=dev_id)
    assert fresh(conn, team, 1)['assignee_email'] == 'dev@example.com'
    post(team['clients']['dev'], BOARD + '/quick', text='Fix the logout page', assignee='pool')
    assert fresh(conn, team, 2)['assignee_id'] is None
    owner_id = acct(conn, 'owner')['id']
    assert post(team['clients']['dev'], BOARD + '/quick', text='Fix it all now', assignee=owner_id).status_code == 403
    assert post(team['clients']['viewer'], BOARD + '/quick', text='Fix it all now').status_code == 403
    assert 'id="task-quick"' not in text(team['clients']['viewer'], BOARD)
    long = post(team['clients']['dev'], BOARD + '/quick', text='x' * 80)
    page = long.get_data(as_text=True)
    assert long.status_code == 400 and 'longer than 70' in page and 'x' * 80 in page
    conn.rollback()
    assert len(tasks.for_project(conn, team['alpha']['id'])) == 2
    away = post(team['clients']['dev'], BOARD + '/quick', text='Fix the header', next='https://evil.example/')
    assert 'evil' not in away.headers['Location']


# ---------- workload ----------

def test_workload_flags_more_than_nine_hours(team, conn, clock):
    add(conn, team, 'Big work for today', due_on=day(0), est='6')
    add(conn, team, 'Late work here', due_on=day(-2), est='4')                    # overdue counts on today
    add(conn, team, 'Work without a date', est='3')
    add(conn, team, 'Owners small task', who='owner', due_on=day(1), est='1')
    add(conn, team, 'Work without hours', who='owner', due_on=day(0))
    dev, owner = taskplan.workload(conn, team['alpha'], acct(conn, 'owner'), START, 0)
    assert dev['email'] == 'dev@example.com' and dev['over'] and dev['load']['today']['minutes'] == 600
    assert dev['load']['unscheduled'] == 180 and not owner['over']
    page = text(team['clients']['owner'], BOARD)
    assert '<details class="workload" open>' in page and '1 over 9 h a day' in page
    assert '10 h today, overloaded' in text(team['clients']['owner'], BOARD + '/new')
    assert 'Today has 10 h of project tasks planned' in text(team['clients']['dev'], '/my')


def test_workload_counts_only_projects_the_viewer_sees_and_no_to_dos(team, conn, clock):
    dev = acct(conn, 'dev')
    beta = projects.create(conn, 'beta', 'Beta', todos._at(START), 'https://github.com/example/beta.git')
    projects.add_member(conn, beta['id'], 'dev@example.com', 'developer', todos._at(START))
    tasks.create(conn, beta, dev, dev, 'Secret beta work', '', START, due_on=day(0), est='8')
    todos.create(conn, dev, 'Private thing', START, due_on=day(0), est='8')
    add(conn, team, 'Alpha work today', due_on=day(0), est='2')

    def today(who):
        [w] = taskplan.workload(conn, team['alpha'], acct(conn, who), START, 0)
        return w['load']['today']['minutes']
    assert today('owner') == 120 and today('dev') == 600 and today('admin') == 600


def test_finished_and_pool_tasks_do_not_count(team, conn, clock):
    row = add(conn, team, 'Finished work today', due_on=day(0), est='5')
    tasks.mark_done(conn, team['alpha'], row, None, START)
    tasks.create(conn, team['alpha'], acct(conn, 'dev'), None, 'Pool work today', '', START, due_on=day(0), est='5')
    conn.commit()
    assert taskplan.workload(conn, team['alpha'], acct(conn, 'owner'), START, 0) == []
    assert 'class="workload"' not in text(team['clients']['owner'], BOARD)


# ---------- the side panel ----------

def test_the_panel_markup_and_the_part_of_the_task_page_it_shows(team, conn, clock):
    add(conn, team, 'Export the orders table')
    dev = team['clients']['dev']
    for view in ('board', 'list'):
        page = text(dev, '%s?view=%s&open=1' % (BOARD, view))
        assert 'data-task-panel data-base="/projects/alpha/tasks"' in page and 'data-task-open="1"' in page
        assert page.count('data-task-board>') == 1
    task = text(dev, BOARD + '/1')
    assert task.count('data-task-body') == 1 and task.index('data-task-body') < task.index('T-1 Export the orders table</h1>')
    viewer = text(team['clients']['viewer'], BOARD + '/1')
    assert 'data-task-body' in viewer and 'Edit task' not in viewer


# ---------- MCP and the API ----------

def test_mcp_adds_edits_and_shows_them(team, conn, app, clock):
    raw = token(conn, 'dev')
    ok(app, raw, 'add_task', project='alpha', title='Export the orders table', due_on=day(2), labels=['bug'], est=1.5, priority=1)
    got = ok(app, raw, 'get_task', project='alpha', number=1)
    assert (got['due_on'], got['labels'], got['est_minutes'], got['priority']) == (day(2), ['bug'], 90, 1)
    out = ok(app, raw, 'edit_task', project='alpha', number=1, due_on=None, labels=[])
    assert out['changed'] == ['due_on', 'labels']
    [row] = ok(app, raw, 'list_tasks', project='alpha')['tasks']
    assert 'due_on' not in row and 'labels' not in row and row['est_minutes'] == 90
    assert 'yyyy-mm-dd' in refused(app, raw, 'edit_task', project='alpha', number=1, due_on='soon')


def test_public_has_them(team, conn, clock):
    row = add(conn, team, 'Export the orders table', due_on=day(2), labels=['bug'])
    out = json.loads(json.dumps(tasks.public(row, START)))
    assert out['due_on'] == day(2) and out['labels'] == ['bug'] and out['est_minutes'] is None
