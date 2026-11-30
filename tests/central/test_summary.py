"""Central service: a finished task's summary views (central task #35, Y4 to Y6): where the time went, the Developer,
Project, Product and Client views, the copied client summary and the cost switch."""
import json
import re

from central import audit, summary, tasks

from .test_access import post
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

FACTS = {
    'cost_usd': 1.25, 'duration_s': 1500, 'attempts': 2, 'window_points': 6.5, 'runs': 3, 'size': 'S',
    'problem': 'People export the table as CSV.', 'out_of_scope': 'Out of scope: Excel files.',
    'items': [{'id': 'A1', 'title': 'Export as CSV', 'state': 'done', 'kind': 'feature',
               'acceptance': 'tests/test_export.py passes.', 'change': 'You can now export the table as CSV.',
               'detail': '', 'tests_added': ['tests/test_export.py']},
              {'id': 'A2', 'title': 'Tidy names', 'state': 'done', 'kind': 'internal', 'acceptance': 'names agree.',
               'change': 'Internal names tidied.', 'detail': '', 'tests_added': []}],
    'commits': ['abc1234 A1 export', 'def5678 A2 tidy'],
    'files': [{'status': 'A', 'path': 'db/migrations/001.sql', 'flags': ['migration']},
              {'status': 'M', 'path': 'app/export.py', 'flags': []}],
    'tests': [{'item': 'A1', 'scope': 'item', 'result': 'pass'}],
    'blocker_answers': [{'item': 'A1', 'question': 'Which delimiter?', 'answer': 'Comma'}],
    'set_aside': [], 'browser_evidence': [{'path': '.auto/evidence/a1.png', 'caption': 'A1 browser acceptance pass'}],
    'follow_ups': ['app/export.py:2 # TODO: stream big tables'], 'suite': '12 passed', 'release': '1.4.0',
}
TIMES = [('task.create', '09:00'), ('task.claim', '09:10'), ('task.plan.post', '09:30'), ('task.plan.changes', '10:00'),
         ('task.plan.post', '10:20'), ('task.plan.approve', '11:00'), ('task.claim', '11:05'), ('task.report', '12:05'),
         ('task.done', '12:35')]


def at(hhmm):
    return '2026-11-23T%s:00Z' % hhmm


def done_task(conn, team, facts=FACTS, times=TIMES, deploy='13:05', title='CSV export', who='dev'):
    row = tasks.create(conn, team['alpha'], team['accounts']['admin'], team['accounts']['dev'], title, '', START)
    n = row['number']
    approver = team['accounts']['manager']['id']
    for action, hhmm in times:
        detail = {'number': n}
        if action == 'task.report':
            detail['result'] = 'done'
        by = approver if action in ('task.plan.approve', 'task.plan.changes', 'task.done') else team['accounts'][who]['id']
        audit.record(conn, action, at(hhmm), account_id=by, project_id=team['alpha']['id'], detail=detail)
    if deploy:
        audit.record(conn, 'supervisor.deploy.done', at(deploy), account_id=approver, project_id=team['alpha']['id'],
                     detail={'sha': 'abc'})
    conn.execute("UPDATE project_task SET status = 'done', merged_at = ?, facts = ?, pr_url = ?, branch = ? WHERE id = ?",
                 (at(times[-1][1]), json.dumps(facts), 'https://github.com/o/r/pull/9',
                  'alok/bhawish-claude-auto-runner/feat/csv', row['id']))
    conn.commit()
    return tasks.get(conn, team['alpha']['id'], n)


def rows_of(conn, team, n):
    by_task, deploys = summary.audit_for(conn, team['alpha']['id'])
    return by_task[n], deploys


def test_phases_add_up_to_create_to_deploy(conn, team):
    row = done_task(conn, team)
    time = summary.phases(*rows_of(conn, team, row['number']))
    got = {p['key']: p['seconds'] for p in time['phases']}
    assert got == {'queued': 600, 'planning': 1200 + 1200, 'review': 1800 + 2400, 'waiting_to_build': 300,
                   'building': 3600, 'merge': 1800, 'deploy': 1800}
    assert sum(got.values()) == time['total'] == 4 * 3600 + 5 * 60 and time['deployed'] is True


def test_without_a_deploy_the_last_phase_is_not_deployed(conn, team):
    row = done_task(conn, team, deploy=None)
    time = summary.phases(*rows_of(conn, team, row['number']))
    assert time['phases'][-1] == {'key': 'deploy', 'label': 'Waiting for deploy', 'seconds': None, 'open': True}
    assert time['deployed'] is False and time['total'] == 3 * 3600 + 35 * 60


def test_developer_and_project_views(conn, team):
    row = done_task(conn, team)
    v = summary.views(conn, team['alpha'], row, START)
    d, p = v['developer'], v['project']
    assert d['flagged'] == [{'status': 'A', 'path': 'db/migrations/001.sql', 'flags': ['migration']}]
    assert d['tests'][0] == {'id': 'A1', 'title': 'Export as CSV', 'added': ['tests/test_export.py'], 'result': 'pass'}
    assert [x['acceptance'] for x in d['verify']] == ['tests/test_export.py passes.', 'names agree.']
    assert p['cost_usd'] == 1.25 and p['plan_rounds'] == 1 and p['attempts'] == 2
    assert p['approved_by'] == 'manager@example.com' and p['merged_by'] == 'manager@example.com'


def test_a_task_without_facts_reads_not_recorded(app, conn, team):
    row = done_task(conn, team, facts={})
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d?view=developer' % row['number']).get_data(as_text=True)
    assert 'not recorded' in page and 'What this task did' in page


def test_a_done_task_has_the_tabs_and_an_open_one_none(app, conn, team):
    row = done_task(conn, team)
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % row['number']).get_data(as_text=True)
    for view in ('developer', 'project', 'product', 'client'):
        assert '?view=%s' % view in page
    assert 'db/migrations/001.sql' in page                              # Developer is the default
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d?view=project' % row['number']).get_data(as_text=True)
    assert 'data-phase="review"' in page and '1 h 10 min' in page and '$1.25' in page
    open_n = tasks.create(conn, team['alpha'], team['accounts']['admin'], team['accounts']['dev'], 'Open one', '', START)['number']
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d' % open_n).get_data(as_text=True)
    assert 'What this task did' not in page


# ---------- Y5: Product and Client ----------

def test_product_view(conn, team):
    row = done_task(conn, team)
    p = summary.views(conn, team['alpha'], row, START)['product']
    assert p['changes'] == [{'id': 'A1', 'kind': 'feature', 'sentence': 'You can now export the table as CSV.'}]
    assert [(a['id'], a['result']) for a in p['acceptance']] == [('A1', 'pass'), ('A2', 'pass')]
    assert p['release'] == '1.4.0' and p['live'] is True and p['status'] == 'live'


def test_client_status_precedence(conn, team):
    waiting = dict(FACTS, set_aside=[{'id': 'A3', 'title': 'Email', 'detail': 'Which mail server should we use?'}])
    assert summary.views(conn, team['alpha'], done_task(conn, team, waiting), START)['client']['status'] == 'waiting for you'
    assert summary.views(conn, team['alpha'], done_task(conn, team, title='Two'), START)['client']['status'] == 'live'
    later = TIMES[:-1] + [('task.done', '14:00')]                 # merged after the project's last deploy
    assert summary.views(conn, team['alpha'], done_task(conn, team, times=later, deploy=None, title='Three'),
                         START)['client']['status'] == 'in testing'


LEAKS = (re.compile(r'\$'), re.compile(r'[\w.+-]+@[\w-]+\.[\w.]+'), re.compile(r'claude-auto-runner'),
         re.compile(r'/projects/'), re.compile(r'/api/'), re.compile(r'feat/csv'), re.compile(r'\b[\w/-]+\.(py|sql|png)\b'))


def assert_no_leaks(text):
    for pattern in LEAKS:
        assert not pattern.search(text), (pattern.pattern, text)


def test_the_client_view_leaks_nothing(conn, team):
    leaky = dict(FACTS, items=FACTS['items'] + [
        {'id': 'A3', 'kind': 'fix', 'change': 'Fixed app/export.py for bob@example.com', 'state': 'done'},
        {'id': 'A4', 'kind': 'feature', 'change': 'See https://internal.example/x', 'state': 'done'}],
        set_aside=[{'id': 'A5', 'title': 'x', 'detail': 'ask ops@example.com about /etc/mail.conf'}])
    row = done_task(conn, team, leaky)
    client = summary.views(conn, team['alpha'], row, START)['client']
    text = summary.client_markdown(client)
    assert_no_leaks(text + json.dumps(client))
    assert 'You can now export the table as CSV.' in text and 'Status: waiting for you' in text
    assert 'A question for you is waiting' in text


# ---------- Y6: the copied summary and the cost switch ----------

def test_client_summary_markdown_and_the_copy_field(app, conn, team):
    row = done_task(conn, team)
    resp = team['clients']['viewer'].get('/projects/alpha/tasks/%d/client-summary.md' % row['number'])
    assert resp.status_code == 200 and resp.headers['Content-Type'].startswith('text/markdown')
    text = resp.get_data(as_text=True)
    assert text.startswith('# CSV export\n') and 'Status: live' in text and 'You can now export the table as CSV.' in text
    assert_no_leaks(text)
    page = team['clients']['dev'].get('/projects/alpha/tasks/%d?view=client' % row['number']).get_data(as_text=True)
    assert '<textarea id="client-summary"' in page and 'data-copy="client-summary"' in page


def test_the_cost_switch_is_owners_only_audited_and_shows_cost(app, conn, team):
    row = done_task(conn, team)
    assert post(team['clients']['manager'], '/projects/alpha/client-shows-cost', value='1').status_code == 404
    assert post(team['clients']['owner'], '/projects/alpha/client-shows-cost', value='1').status_code == 302
    assert audit.rows(conn, 'project.client_shows_cost')[-1]['detail'] == {'from': False, 'to': True}
    text = team['clients']['viewer'].get('/projects/alpha/tasks/%d/client-summary.md' % row['number']).get_data(as_text=True)
    assert 'Cost: $1.25' in text and 'Time taken: 4 h 5 min' in text
    assert post(team['clients']['admin'], '/projects/alpha/client-shows-cost', value='0').status_code == 302


def test_an_open_task_has_no_client_summary(app, conn, team):
    n = tasks.create(conn, team['alpha'], team['accounts']['admin'], team['accounts']['dev'], 'Open', '', START)['number']
    assert team['clients']['viewer'].get('/projects/alpha/tasks/%d/client-summary.md' % n).status_code == 404
