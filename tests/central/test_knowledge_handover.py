"""Central service: handover and obligations (decision record 0013, phase 4, knowledge_handover.py). When a person
leaves (account disabled, or removed from a project), what only they held is listed and the managers are told once;
a manager gives each item to someone or accepts it; commitments and access rotations that fall due remind someone."""
import datetime

from central import accounts, audit, knowledge, knowledge_brief, knowledge_handover, tasks

from .test_access import post
from .test_knowledge import acct, rec
from .test_mcp import confirmed, ok, refused, token
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, add, clock, team  # noqa: F401  (fixtures)


def notes(conn, kind):
    return conn.query("SELECT n.*, a.email FROM notification n JOIN account a ON a.id = n.account_id WHERE n.kind = ?"
                      " ORDER BY a.email, n.created_at", (kind,))


def items(conn, team, state='open'):
    return conn.query("SELECT * FROM knowledge_handover WHERE project_id = ? AND state = ? ORDER BY item_ref",
                      (team['alpha']['id'], state))


def held_by_dev(conn, team):
    dev = acct(conn, 'dev')
    access = rec(conn, team, kind='access', title='Prod DB admin', owner=dev, attrs={'location': 'Vault, entry prod'})
    promise = rec(conn, team, kind='commitment', title='Invoice export for Acme', owner=dev)
    rec(conn, team, kind='commitment', title='Already met', owner=dev, state='met')
    n = add(team)                                               # assigned to dev, open
    return access, promise, n


def disable_on_the_page(team, who='dev'):
    acc = team['accounts'][who] if who in team['accounts'] else None
    return post(team['clients']['admin'], '/admin/accounts/%s/disabled' % acc['id'], disabled='1', confirm='1')


def test_disabling_lists_what_only_they_held_and_tells_the_managers_once(team, conn):
    access, promise, n = held_by_dev(conn, team)
    assert disable_on_the_page(team).status_code == 302
    assert [(i['item_ref'], i['cause']) for i in items(conn, team)] == [
        ('node:%d' % access['number'], 'disabled'), ('node:%d' % promise['number'], 'disabled'), ('task:%d' % n, 'disabled')]
    got = notes(conn, 'handover')
    assert [r['email'] for r in got] == ['manager@example.com', 'owner@example.com']
    assert got[0]['text'] == ('dev@example.com can no longer sign in and held 3 things only they knew: give each to '
                              'someone or accept it.') and got[0]['link'] == '/projects/alpha/knowledge#handover'
    accounts.set_disabled(conn, team['accounts']['dev']['id'], False)
    disable_on_the_page(team)                                   # again: nothing new
    assert len(items(conn, team)) == 3 and len(notes(conn, 'handover')) == 2
    b = knowledge_brief.brief(conn, team['alpha'], START)
    assert len(b['handover']) == 3 and '3 items dev@example.com held still wait for a new holder' in \
        [g['text'] for g in b['gaps']]
    assert audit.rows(conn, 'knowledge.handover')[0]['detail']['items'] == 3


def test_removing_a_member_on_the_page(team, conn, app):
    held_by_dev(conn, team)
    resp = post(team['clients']['owner'], '/projects/alpha/members/%s/remove' % team['accounts']['dev']['id'], confirm='1')
    assert resp.status_code == 302 and {i['cause'] for i in items(conn, team)} == {'removed'}
    assert 'was removed from the project' in notes(conn, 'handover')[0]['text']


def test_removing_over_mcp_and_disabling_over_mcp(team, conn, app):
    held_by_dev(conn, team)
    confirmed(app, token(conn, 'owner'), 'remove_member', project='alpha', email='dev@example.com')
    assert len(items(conn, team)) == 3
    conn.execute('DELETE FROM knowledge_handover')
    conn.commit()
    confirmed(app, token(conn, 'admin'), 'set_account_disabled', email='dev@example.com', disabled=True)
    assert len(items(conn, team)) == 3                    # the task stays assigned to them after the removal


def test_the_disable_stands_when_the_table_is_missing(team, conn):
    held_by_dev(conn, team)
    conn.execute('DROP TABLE knowledge_handover')
    conn.commit()
    assert disable_on_the_page(team).status_code == 302
    assert accounts.get(conn, team['accounts']['dev']['id'])['disabled']
    assert knowledge_brief.brief(conn, team['alpha'], START)['handover'] == []


def test_a_manager_reassigns_or_accepts_and_the_notification_ends_with_the_last(team, conn, app):
    access, promise, n = held_by_dev(conn, team)
    disable_on_the_page(team)
    by_ref = {i['item_ref']: i['id'] for i in items(conn, team)}
    manager = token(conn, 'manager')
    assert 'managers' in str(refused(app, token(conn, 'viewer'), 'resolve_handover', project='alpha',
                                     id=by_ref['task:%d' % n], action='accept', reason='x'))
    listed = ok(app, manager, 'list_handover', project='alpha')['items']
    assert [i['item'] for i in listed] == sorted(by_ref) and listed[0]['person'] == 'dev@example.com'

    got = ok(app, manager, 'resolve_handover', project='alpha', id=by_ref['node:%d' % access['number']],
             action='reassign', to='manager@example.com')
    assert got['state'] == 'reassigned' and got['resolution'] == 'given to manager@example.com'
    entry = knowledge.get(conn, team['alpha'], access['number'])
    assert entry['owner'] == 'manager@example.com' and entry['history'][0]['reason'] == 'handover from a person who left'

    assert 'say why' in str(refused(app, manager, 'resolve_handover', project='alpha',
                                    id=by_ref['node:%d' % promise['number']], action='accept'))
    ok(app, manager, 'resolve_handover', project='alpha', id=by_ref['node:%d' % promise['number']], action='accept',
       reason='Acme cancelled; nobody needs it')
    assert all(r['resolved_at'] is None for r in notes(conn, 'handover'))

    resp = post(team['clients']['owner'], '/projects/alpha/knowledge/handover/%s' % by_ref['task:%d' % n],
                action='reassign', to='owner@example.com')
    assert resp.status_code == 302
    assert tasks.get(conn, team['alpha']['id'], n)['assignee_email'] == 'owner@example.com'
    assert items(conn, team) == [] and all(r['resolved_at'] for r in notes(conn, 'handover'))
    assert [r['detail']['action'] for r in audit.rows(conn, 'knowledge.handover')] == [
        'opened', 'reassign', 'accept', 'reassign']
    assert 'already handed over' in str(refused(app, manager, 'resolve_handover', project='alpha',
                                                id=by_ref['task:%d' % n], action='accept', reason='x'))


def test_the_handover_form_is_for_managers(team, conn):
    held_by_dev(conn, team)
    disable_on_the_page(team)
    item = items(conn, team)[0]
    assert 'Give</button>' in team['clients']['manager'].get('/projects/alpha/knowledge').get_data(as_text=True)
    assert 'Give</button>' not in team['clients']['viewer'].get('/projects/alpha/knowledge').get_data(as_text=True)
    assert post(team['clients']['viewer'], '/projects/alpha/knowledge/handover/%s' % item['id'],
                action='accept', reason='x').status_code == 404
    resp = post(team['clients']['manager'], '/projects/alpha/knowledge/handover/%s' % item['id'], action='accept')
    assert resp.status_code == 400 and 'say why' in resp.get_data(as_text=True)


# ---------- what falls due ----------

def test_due_commitments_and_rotations_remind_once_a_day(team, conn, clock):
    dev = acct(conn, 'dev')
    soon = rec(conn, team, kind='commitment', title='SSO for Beta', owner=dev, attrs={'due_on': '2026-11-26'})
    rec(conn, team, kind='commitment', title='Far away', owner=dev, attrs={'due_on': '2027-03-01'})
    late = rec(conn, team, kind='commitment', title='Invoice export', attrs={'due_on': '2026-11-01'})
    rec(conn, team, kind='access', title='Stripe key', owner=dev, attrs={'location': 'Vault, entry stripe',
                                                                          'rotate_on': '2026-11-22'})
    knowledge_handover.remind_due(conn, team['alpha'], START)
    got = [(r['email'], r['text']) for r in notes(conn, 'due')]
    assert ('dev@example.com', 'Due 2026-11-26: SSO for Beta') in got
    assert ('dev@example.com', 'Rotate access Stripe key (rotation was due 2026-11-22)') in got
    assert ('manager@example.com', 'Overdue since 2026-11-01: Invoice export') in got           # no owner: managers
    assert ('owner@example.com', 'Overdue since 2026-11-01: Invoice export') in got
    assert not any('Far away' in t for _, t in got) and len(got) == 4
    knowledge_handover.remind_due(conn, team['alpha'], START + datetime.timedelta(hours=2))
    assert len(notes(conn, 'due')) == 4                                        # the same day: nothing new
    knowledge_handover.remind_due(conn, team['alpha'], START + datetime.timedelta(days=1))
    assert len(notes(conn, 'due')) == 8
    assert {r['link'] for r in notes(conn, 'due')} >= {'/projects/alpha/knowledge/%d' % soon['number'],
                                                       '/projects/alpha/knowledge/%d' % late['number']}


def test_opening_the_board_reminds(team, conn):
    rec(conn, team, kind='commitment', title='SSO for Beta', owner=acct(conn, 'dev'), attrs={'due_on': '2026-11-24'})
    team['clients']['viewer'].get('/projects/alpha/tasks')
    assert [r['email'] for r in notes(conn, 'due')] == ['dev@example.com']
