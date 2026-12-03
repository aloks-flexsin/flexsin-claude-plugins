"""Central service: MCP tools for project work (central task T-54): tasks, plans, blockers, runners, notifications and
reports. Each runs the page's own function and role check, so a person gets through MCP what they get in the browser."""
import json

from central import accounts, audit, mcp, notifications, runners, tasks

from .test_blockers import START as B_START, blocker_row, w  # noqa: F401  (fixtures)
from .test_mcp import acct, confirmed, ok, refused, token
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)


def task(conn, team, who='dev', title='Fix login'):
    a = acct(conn, who)
    return tasks.create(conn, team['alpha'], a, a, title, 'Details.', START)['number']


def plan_waiting(conn, team, who='owner', title='CSV export'):
    a = acct(conn, who)
    t = tasks.create(conn, team['alpha'], a, a, title, 'Users need it.', START)
    _, claim = tasks.take_next(conn, team['alpha'], a, 'owner-runner', START)
    tasks.post_plan(conn, team['alpha'], t['number'], claim, '## Intent\nCSV.', '- [ ] **E1 x.**', START)
    return t['number']


def status(conn, team, n):
    return tasks.get(conn, team['alpha']['id'], n)['status']


# ---------- plans ----------

def test_my_work_lists_what_waits_for_me_by_role(team, conn, app):
    n = plan_waiting(conn, team)
    manager = ok(app, token(conn, 'manager'), 'my_work')
    assert [(w_['kind'], w_['number']) for w_ in manager['waiting_for_you']] == [('plan', n)]
    assert ok(app, token(conn, 'viewer'), 'my_work')['waiting_for_you'] == []
    assert ok(app, token(conn, 'owner'), 'my_work')['waiting_for_you'][0]['number'] == n      # their own plan waits too


def test_only_those_who_may_decide_a_plan_can(team, conn, app):
    n = plan_waiting(conn, team)
    assert 'only the assignee' in refused(app, token(conn, 'viewer'), 'decide_plan', project='alpha', number=n, decision='approve')
    assert 'only the assignee' in refused(app, token(conn, 'dev'), 'decide_plan', project='alpha', number=n, decision='approve')
    assert status(conn, team, n) == 'plan_review'
    manager = token(conn, 'manager')
    assert 'say what should change' in refused(app, manager, 'decide_plan', project='alpha', number=n, decision='changes')
    out = ok(app, manager, 'decide_plan', project='alpha', number=n, decision='approve')
    assert out['status'] == 'approved' and status(conn, team, n) == 'approved'
    rows = audit.rows(conn, 'task.plan.approve')
    assert len(rows) == 1 and rows[0]['detail']['via'] == 'mcp' and rows[0]['account_id'] == acct(conn, 'manager')['id']
    assert 'no plan waiting' in refused(app, manager, 'decide_plan', project='alpha', number=n, decision='approve')


def test_get_task_says_what_the_person_may_do(team, conn, app):
    n = plan_waiting(conn, team)
    assert ok(app, token(conn, 'manager'), 'get_task', project='alpha', number=n)['you_can']['decide_plan'] is True
    assert ok(app, token(conn, 'viewer'), 'get_task', project='alpha', number=n)['you_can']['decide_plan'] is False


# ---------- edit, close, release, manual, take ----------

def test_edit_a_task(team, conn, app):
    n = task(conn, team)
    assert 'only the assignee' in refused(app, token(conn, 'viewer'), 'edit_task', project='alpha', number=n, title='Hacked')
    out = ok(app, token(conn, 'dev'), 'edit_task', project='alpha', number=n, title='Fix the login page')
    assert 'title' in out['changed'] and tasks.get(conn, team['alpha']['id'], n)['title'] == 'Fix the login page'
    assert audit.rows(conn, 'task.edit')[-1]['detail']['via'] == 'mcp'
    assert 'nothing to change' in refused(app, token(conn, 'dev'), 'edit_task', project='alpha', number=n)


def test_close_a_task(team, conn, app):
    n = task(conn, team)
    assert 'closes a task' in refused(app, token(conn, 'viewer'), 'close_task', project='alpha', number=n, **{'as': 'closed', 'reason': 'x'})
    manager = token(conn, 'manager')
    assert 'say why' in refused(app, manager, 'close_task', project='alpha', number=n, **{'as': 'closed'})
    assert 'https' in refused(app, manager, 'close_task', project='alpha', number=n, **{'as': 'done_elsewhere'})
    assert confirmed(app, manager, 'close_task', project='alpha', number=n, **{'as': 'closed', 'reason': 'Not needed'})['status'] == 'closed'
    assert status(conn, team, n) == 'closed'
    assert audit.rows(conn, 'task.close')[-1]['detail']['via'] == 'mcp'
    m = task(conn, team, title='Done already')
    assert confirmed(app, manager, 'close_task', project='alpha', number=m, **{'as': 'done_elsewhere',
                                                                        'pr_url': 'https://github.com/o/r/pull/1'})['status'] == 'done_elsewhere'


def test_release_manual_and_take(team, conn, app):
    n = task(conn, team)
    assert 'only the assignee' in refused(app, token(conn, 'viewer'), 'release_task', project='alpha', number=n, assignee='pool')
    assert 'developer or above' in refused(app, token(conn, 'manager'), 'release_task', project='alpha', number=n,
                                           assignee='viewer@example.com')
    ok(app, token(conn, 'manager'), 'release_task', project='alpha', number=n, assignee='pool')
    assert tasks.get(conn, team['alpha']['id'], n)['assignee_id'] is None
    assert audit.rows(conn, 'task.reassign')[-1]['detail']['via'] == 'mcp'
    assert 'cannot take' in refused(app, token(conn, 'viewer'), 'take_task', project='alpha', number=n)
    ok(app, token(conn, 'dev'), 'take_task', project='alpha', number=n)
    assert tasks.get(conn, team['alpha']['id'], n)['assignee_id'] == acct(conn, 'dev')['id']

    assert 'only the assignee' in refused(app, token(conn, 'viewer'), 'set_task_manual', project='alpha', number=n, manual=True)
    assert ok(app, token(conn, 'manager'), 'set_task_manual', project='alpha', number=n, manual=True)['manual'] is True
    assert tasks.manual(tasks.get(conn, team['alpha']['id'], n))
    assert audit.rows(conn, 'task.manual')[-1]['detail']['via'] == 'mcp'


# ---------- blockers ----------

def test_blockers_are_read_by_members_and_answered_by_managers(w):
    app, conn = w['app'], w['conn']

    def tok(who):
        return mcp.create_token(conn, accounts.find_by_email(conn, '%s@example.com' % who), 'c', 'full', 90, B_START)[0]
    viewer, developer, manager = tok('viewer'), tok('developer'), tok('manager')
    listed = ok(app, viewer, 'list_blockers', project='alpha')
    assert listed['can_answer'] is False and {b['blocker_id'] for b in listed['blockers']} == {'B-colour', 'B-old'}
    assert 'Which colour' in json.dumps(listed)
    got = ok(app, viewer, 'get_blocker', project='alpha', blocker_id='B-colour')
    assert [o['label'] for o in got['options']] == ['Orange', 'Blue'] and got['recommendation'] == 'Orange'
    assert got['you_can_answer'] is False
    waiting = ok(app, manager, 'my_work')['waiting_for_you']
    assert {x['blocker_id'] for x in waiting if x['kind'] == 'blocker'} == {'B-colour', 'B-old'}

    for who in (viewer, developer):
        assert 'only managers' in refused(app, who, 'answer_blocker', project='alpha', blocker_id='B-colour', option='Orange')
    assert 'listed options' in refused(app, manager, 'answer_blocker', project='alpha', blocker_id='B-colour', option='Green')
    assert 'option or a text' in refused(app, manager, 'answer_blocker', project='alpha', blocker_id='B-colour')
    assert blocker_row(w)['status'] == 'OPEN'
    ok(app, manager, 'answer_blocker', project='alpha', blocker_id='B-colour', option='Orange', text='Brand colour')
    assert blocker_row(w)['status'] == 'PENDING_DELIVERY'
    assert 'cannot be answered again' in refused(app, manager, 'answer_blocker', project='alpha', blocker_id='B-colour', option='Blue')
    assert 'no blocker' in refused(app, manager, 'get_blocker', project='alpha', blocker_id='B-nope')
    assert ok(app, viewer, 'list_blockers', project='alpha', waiting_only=False)['blockers'][0]['blocker_id']


# ---------- runners ----------

def test_runner_controls_follow_the_runners_person_and_admins(team, conn, app):
    owner = acct(conn, 'owner')
    runners.beat(conn, team['alpha'], owner, 'owner-laptop', 'watching', None, 0, START)
    rid = runners.for_project(conn, team['alpha']['id'])[0]['id']
    listed = ok(app, token(conn, 'manager'), 'list_runners', project='alpha')['runners'][0]
    assert listed['label'] == 'owner-laptop' and listed['you_can_control'] is False
    assert 'dev@example.com' in listed['can_be_given_to']
    assert 'own person' in refused(app, token(conn, 'manager'), 'control_runner', project='alpha', runner_id=rid, action='pause')
    assert ok(app, token(conn, 'owner'), 'control_runner', project='alpha', runner_id=rid, action='pause')['asked'] == 'pause'
    assert runners.by_id(conn, team['alpha']['id'], rid)['control'] == 'pause'
    assert audit.rows(conn, 'runner.pause')[-1]['detail']['via'] == 'mcp'
    ok(app, token(conn, 'admin'), 'control_runner', project='alpha', runner_id=rid, action='resume')
    assert runners.by_id(conn, team['alpha']['id'], rid)['control'] is None
    assert 'no runner' in refused(app, token(conn, 'owner'), 'control_runner', project='alpha', runner_id='nope', action='stop')
    assert 'cannot give' in refused(app, token(conn, 'viewer'), 'hand_over_runner', project='alpha', runner_id=rid, to='dev@example.com')
    assert 'no account' in refused(app, token(conn, 'manager'), 'hand_over_runner', project='alpha', runner_id=rid, to='nobody@example.com')
    ok(app, token(conn, 'manager'), 'hand_over_runner', project='alpha', runner_id=rid, to='dev@example.com')
    assert runners.by_id(conn, team['alpha']['id'], rid)['account_id'] == acct(conn, 'dev')['id']


# ---------- notifications, runs, reports ----------

def test_notifications(team, conn, app):
    dev = acct(conn, 'dev')
    notifications.notify(conn, [dev['id']], team['alpha'], 'changes', 'Changes asked on T-1', '/projects/alpha/tasks/1', 'k1', START)
    conn.commit()
    raw = token(conn, 'dev')
    listed = ok(app, raw, 'list_notifications')['notifications']
    assert [(n['project'], n['text'], n['read']) for n in listed] == [('alpha', 'Changes asked on T-1', False)]
    assert ok(app, token(conn, 'owner'), 'list_notifications')['notifications'] == []
    assert 'no such notification' in refused(app, token(conn, 'owner'), 'mark_notifications_read', id=listed[0]['id'])
    assert ok(app, raw, 'mark_notifications_read', id=listed[0]['id'])['marked_read'] == 1
    assert ok(app, raw, 'list_notifications', unread_only=True)['notifications'] == []
    assert ok(app, raw, 'mark_notifications_read')['marked_read'] == 0


def test_runs_reports_and_client_summary(team, conn, app):
    raw = token(conn, 'viewer')
    assert ok(app, raw, 'list_runs', project='alpha') == {'project': 'alpha', 'total': 0, 'runs': []}
    assert 'weeks' in ok(app, raw, 'project_report', project='alpha')['report']
    n = task(conn, team)
    assert 'only a done task' in refused(app, raw, 'client_summary', project='alpha', number=n)
    assert 'no project' in refused(app, raw, 'list_runs', project='nope')


def test_the_page_activity_says_through_claude(team, conn, app):
    from central import shell
    n = plan_waiting(conn, team)
    ok(app, token(conn, 'manager'), 'decide_plan', project='alpha', number=n, decision='approve')
    row = audit.rows(conn, 'task.plan.approve')[-1]
    sentence = shell._sentence(dict(row, detail=json.dumps(row['detail']), email='manager@example.com', name=None), 'alpha')
    assert sentence['text'].endswith('(through Claude)')
