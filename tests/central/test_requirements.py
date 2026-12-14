"""Central service: the intake stage (decision record 0015, requirements.py): requirements in project memory, bulk
recording, baselines in auto and manual mode, change requests, traces, coverage and the backlog."""
import json

import pytest

from central import audit, knowledge, notifications, projects, requirements, tasks

from .test_knowledge import acct, err, rec, role
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)


def req(ref='FR-001', title='Users export orders', state=None, finding='covered', **fields):
    row = {'ref': ref, 'title': title, 'type': 'functional', 'source': 'requirements.md 3.1',
           'acceptance': 'a CSV with every order downloads', 'finding': finding}
    if state:
        row['state'] = state
    row.update(fields)
    return row


def record(conn, team, rows, who='dev'):
    return requirements.record_requirements(conn, team['alpha'], acct(conn, who), role(conn, team, who), rows, START)


def project(conn, team):
    return projects.get_by_slug(conn, 'alpha')


def manual(conn, team):
    projects.set_autonomy(conn, team['alpha']['id'], 'manual')
    conn.commit()
    team['alpha'] = project(conn, team)


def propose(conn, team, who='dev', **kw):
    return requirements.propose_baseline(conn, project(conn, team), acct(conn, who), role(conn, team, who), START, **kw)


def decide(conn, team, version, who='manager'):
    return requirements.decide_baseline(conn, project(conn, team), acct(conn, who), role(conn, team, who), version, START)


def state_of(conn, team, version):
    return knowledge._by_source(conn, team['alpha'], 'baseline:%d' % version)['state']


def managers(conn):
    """The account ids of alpha's managers and above (its manager and owner)."""
    return {acct(conn, who)['id'] for who in ('manager', 'owner')}


def confirmed(conn, team, *refs):
    record(conn, team, [req(r, 'Requirement %s' % r, state='confirmed') for r in refs])


# ---------- the requirement kind (A1) ----------

def test_a_requirement_records_with_its_ref_and_finding(team, conn):
    row = rec(conn, team, kind='requirement', title='Users export orders',
              attrs={'ref': 'FR-001', 'type': 'functional', 'finding': 'missing', 'source': 'spec.md 2'})
    v = knowledge.view(row)
    assert v['state'] == 'draft' and v['fields']['ref'] == 'FR-001' and row['source_ref'] == 'req:FR-001'


def test_a_bad_ref_type_or_finding_is_refused(team, conn):
    assert 'FR-, NFR- or BR-' in err(rec, conn, team, kind='requirement', title='x', attrs={'ref': 'REQ-1'})
    assert 'FR-, NFR- or BR-' in err(rec, conn, team, kind='requirement', title='x', attrs={})
    assert 'type is one of' in err(rec, conn, team, kind='requirement', title='x', attrs={'ref': 'FR-001', 'type': 'nice'})
    assert 'finding is one of' in err(rec, conn, team, kind='requirement', title='x',
                                      attrs={'ref': 'FR-001', 'finding': 'great'})


def test_a_ref_is_unique_per_project_with_409(team, conn):
    rec(conn, team, kind='requirement', title='One', attrs={'ref': 'FR-001'})
    with pytest.raises(knowledge.KnowledgeError) as e:
        rec(conn, team, kind='requirement', title='Two', attrs={'ref': 'FR-001'})
    assert e.value.status == 409 and 'already K-1' in str(e.value)
    beta = projects.create(conn, 'beta', 'Beta', '2026-11-01T00:00:00Z', 'https://github.com/example/beta.git')
    projects.add_member(conn, beta['id'], 'dev@example.com', 'developer', '2026-11-01T00:00:00Z')
    other = knowledge.record(conn, beta, acct(conn, 'dev'), 'requirement', 'One', START, attrs={'ref': 'FR-001'},
                             role='developer')
    assert other['number'] == 1


def test_a_requirement_keeps_its_ref_and_a_baseline_is_never_recorded_or_edited_directly(team, conn):
    r = rec(conn, team, kind='requirement', title='One', attrs={'ref': 'FR-001'})
    assert 'keeps its ref' in err(knowledge.edit, conn, team['alpha'], acct(conn, 'dev'), 'developer', r['number'],
                                  START, 'rename', attrs={'ref': 'FR-002'})
    assert 'propose_baseline' in err(rec, conn, team, kind='baseline', title='v1')
    confirmed(conn, team, 'FR-002')
    b = propose(conn, team)
    assert 'only through propose_baseline' in err(knowledge.edit, conn, team['alpha'], acct(conn, 'manager'), 'manager',
                                                  b['number'], START, 'why', title='x')
    assert 'not superseded' in err(knowledge.supersede, conn, team['alpha'], acct(conn, 'manager'), 'manager',
                                   b['number'], r['number'], START, 'why')


def test_existing_kinds_behave_as_before(team, conn):
    a = rec(conn, team, kind='system', title='Postgres', source_ref='sys:1')
    assert rec(conn, team, kind='system', title='Other', source_ref='sys:1')['number'] == a['number']


# ---------- bulk recording (A2) ----------

def test_bulk_record_then_a_rerun_updates_with_a_revision(team, conn):
    out = record(conn, team, [req('FR-001'), req('NFR-001', 'Pages load in 2 s', type='non_functional',
                                                finding='missing')])
    assert (out['added'], out['changed'], out['unchanged']) == (2, 0, 0)
    assert [e['ref'] for e in out['entries']] == ['FR-001', 'NFR-001']
    again = record(conn, team, [req('FR-001'), req('NFR-001', 'Pages load in 1 s', type='non_functional',
                                                  finding='missing')])
    assert (again['added'], again['changed'], again['unchanged']) == (0, 1, 1)
    entry = knowledge.get(conn, team['alpha'], 2)
    assert entry['title'] == 'Pages load in 1 s' and entry['history'][0]['reason'] == 'intake re-run'
    assert len(knowledge.get(conn, team['alpha'], 1)['history']) == 0


def test_one_invalid_row_records_nothing(team, conn):
    assert 'finding is one of' in err(record, conn, team, [req('FR-001'), req('FR-002', finding='odd')])
    assert 'twice' in err(record, conn, team, [req('FR-001'), req('FR-001')])
    assert 'FR-, NFR- or BR-' in err(record, conn, team, [req('X-1')])
    assert conn.query_one("SELECT COUNT(*) AS n FROM knowledge_node")['n'] == 0


def test_viewers_cannot_record_and_others_entries_need_a_manager(team, conn):
    assert 'cannot record' in err(record, conn, team, [req()], who='viewer')
    record(conn, team, [req()], who='manager')
    assert 'cannot change FR-001' in err(record, conn, team, [req(title='Changed')])
    assert record(conn, team, [req()])['unchanged'] == 1          # unchanged rows need no right to change


def test_search_by_finding(team, conn):
    record(conn, team, [req('FR-001'), req('FR-002', finding='missing'), req('FR-003', finding='missing')])
    found = knowledge.search(conn, team['alpha'], kind='requirement', finding='missing')
    assert sorted(json.loads(r['attrs'])['ref'] for r in found) == ['FR-002', 'FR-003']
    assert [r['ref'] for r in requirements.register(conn, team['alpha'], 'missing')] == ['FR-002', 'FR-003']


def test_a_row_links_its_blockers(team, conn):
    conn.execute("INSERT INTO blocker (id, project_id, blocker_id, question, body, status, created_at, updated_at)"
                 " VALUES ('b1', ?, 'T1-ab', 'Which currency?', '{}', 'OPEN', '2026-11-23T09:00:00Z',"
                 " '2026-11-23T09:00:00Z')", (team['alpha']['id'],))
    conn.commit()
    record(conn, team, [req(state='open', blockers=['T1-ab'])])
    assert knowledge.get(conn, team['alpha'], 1)['links']['out'][0]['ref'] == 'blocker:T1-ab'
    assert 'does not exist' in err(record, conn, team, [req('FR-002', blockers=['nope'])])


# ---------- baselines (A4) ----------

def test_auto_mode_approves_a_proposed_baseline_at_once(team, conn):
    confirmed(conn, team, 'FR-001', 'FR-002')
    b = requirements.baseline_view(propose(conn, team))
    assert (b['version'], b['state'], b['refs'], b['approved_by']) == (1, 'approved', ['FR-001', 'FR-002'], 'auto')
    assert [r['ref'] for r in requirements.register(conn, team['alpha']) if r['in_baseline'] == 1] == ['FR-001', 'FR-002']
    told = conn.query("SELECT * FROM notification WHERE kind = 'baseline'")          # managers and above only
    assert {n['account_id'] for n in told} == managers(conn) and 'automatically' in told[0]['text']
    confirmed(conn, team, 'FR-003')
    b2 = requirements.baseline_view(propose(conn, team))
    assert (b2['version'], b2['state'], b2['changed']) == (2, 'approved', ['FR-003'])
    assert state_of(conn, team, 1) == 'replaced'
    assert propose(conn, team)['number'] == knowledge._by_source(conn, team['alpha'], 'baseline:2')['number']  # same


def test_manual_mode_waits_for_a_manager(team, conn):
    manual(conn, team)
    confirmed(conn, team, 'FR-001')
    assert propose(conn, team)['state'] == 'draft'
    n = conn.query("SELECT * FROM notification WHERE kind = 'baseline'")
    assert {x['account_id'] for x in n} == managers(conn) and 'waits for approval' in n[0]['text']
    with pytest.raises(knowledge.KnowledgeError) as e:
        decide(conn, team, 1, who='dev')
    assert e.value.status == 403
    assert decide(conn, team, 1)['state'] == 'approved'
    assert decide(conn, team, 1)['state'] == 'approved'                                  # approving twice: a no-op
    assert [x['detail']['version'] for x in audit.rows(conn, 'baseline.approve')] == [1]
    assert conn.query_one("SELECT resolved_at FROM notification WHERE kind = 'baseline' AND text LIKE '%waits%'")[
        'resolved_at']
    confirmed(conn, team, 'FR-002')
    assert propose(conn, team)['state'] == 'draft' and state_of(conn, team, 1) == 'approved'
    propose(conn, team, refs=['FR-001'])                       # an open draft is updated, not doubled
    assert len(requirements.baseline_rows(conn, team['alpha'])) == 2
    decide(conn, team, 2)
    assert (state_of(conn, team, 1), state_of(conn, team, 2)) == ('replaced', 'approved')
    assert 'no baseline v9' in err(decide, conn, team, 9)


def test_only_confirmed_requirements_go_in_a_baseline(team, conn):
    record(conn, team, [req('FR-001'), req('FR-002', state='confirmed')])
    assert 'FR-001 is draft' in err(propose, conn, team, refs=['FR-001'])
    assert 'not a requirement' in err(propose, conn, team, refs=['FR-009'])
    assert 'cannot propose' in err(propose, conn, team, who='viewer')
    assert propose(conn, team)['state'] == 'approved'
    other = projects.create(conn, 'empty', 'Empty', '2026-11-01T00:00:00Z', 'https://github.com/example/empty.git')
    projects.add_member(conn, other['id'], 'dev@example.com', 'developer', '2026-11-01T00:00:00Z')
    assert 'no confirmed requirement' in err(requirements.propose_baseline, conn, other, acct(conn, 'dev'),
                                             'developer', START)


# ---------- change requests (A6) ----------

def _edit(conn, team, ref, who='manager', **kw):
    number = requirements.by_ref(conn, team['alpha'])[ref]['number']
    return knowledge.edit(conn, project(conn, team), acct(conn, who), role(conn, team, who), number, START,
                          'client asked', **kw)


def test_manual_mode_change_request_opens_and_extends_a_draft(team, conn):
    manual(conn, team)
    confirmed(conn, team, 'FR-001', 'FR-002', 'FR-003')
    propose(conn, team)
    decide(conn, team, 1)
    conn.execute("DELETE FROM notification")
    conn.commit()
    _edit(conn, team, 'FR-002', attrs={'acceptance': 'a CSV and a PDF'})
    b2 = requirements.baseline_view(requirements.draft(conn, team['alpha']))
    assert (b2['version'], b2['changed'], b2['refs']) == (2, ['FR-002'], ['FR-001', 'FR-002', 'FR-003'])
    assert state_of(conn, team, 1) == 'approved'
    _edit(conn, team, 'FR-003', state='dropped')
    b2 = requirements.baseline_view(requirements.draft(conn, team['alpha']))
    assert (b2['version'], b2['changed'], b2['refs']) == (2, ['FR-002', 'FR-003'], ['FR-001', 'FR-002'])
    assert len(requirements.baseline_rows(conn, team['alpha'])) == 2
    # the editing manager is not told about their own change; the owner is a manager and above too
    told = conn.query("SELECT account_id FROM notification WHERE kind = 'baseline'")
    assert [t['account_id'] for t in told] == [acct(conn, 'owner')['id']]


def test_auto_mode_change_request_is_approved_at_once(team, conn):
    confirmed(conn, team, 'FR-001', 'FR-002')
    propose(conn, team)
    _edit(conn, team, 'FR-001', who='dev', title='Users export orders as CSV')
    assert (state_of(conn, team, 1), state_of(conn, team, 2)) == ('replaced', 'approved')
    assert requirements.baseline_view(requirements.approved(conn, team['alpha']))['changed'] == ['FR-001']
    _edit(conn, team, 'FR-001', who='dev', title='Users export orders as CSV and PDF')
    assert state_of(conn, team, 3) == 'approved'
    assert len(conn.query("SELECT id FROM notification WHERE kind = 'baseline'")) == 3 * len(managers(conn))  # per approval


def test_a_requirement_outside_the_baseline_opens_nothing(team, conn):
    confirmed(conn, team, 'FR-001')
    propose(conn, team)
    record(conn, team, [req('FR-002', state='confirmed')])
    _edit(conn, team, 'FR-002', title='Something else')
    record(conn, team, [req('FR-003')])
    _edit(conn, team, 'FR-003', title='Draft change')
    assert len(requirements.baseline_rows(conn, team['alpha'])) == 1


def test_superseding_a_baselined_requirement_is_a_change_request(team, conn):
    confirmed(conn, team, 'FR-001', 'FR-002')
    propose(conn, team)
    new = rec(conn, team, kind='requirement', title='Export v2', attrs={'ref': 'FR-003'})
    knowledge.supersede(conn, project(conn, team), acct(conn, 'manager'), 'manager',
                        requirements.by_ref(conn, team['alpha'])['FR-001']['number'], new['number'], START, 'replaced')
    b = requirements.baseline_view(requirements.approved(conn, team['alpha']))
    assert (b['version'], b['refs'], b['changed']) == (2, ['FR-002'], ['FR-001'])


def test_an_intake_rerun_that_changes_a_baselined_requirement_is_a_change_request(team, conn):
    confirmed(conn, team, 'FR-001')
    propose(conn, team)
    record(conn, team, [req('FR-001', 'Requirement FR-001 (revised)', state='confirmed')])
    assert requirements.baseline_view(requirements.approved(conn, team['alpha']))['version'] == 2


def test_a_failing_notification_rolls_the_edit_back(team, conn, monkeypatch):
    confirmed(conn, team, 'FR-001')
    propose(conn, team)

    def boom(*a, **k):
        raise RuntimeError('notification store down')
    monkeypatch.setattr(notifications, 'notify', boom)
    with pytest.raises(RuntimeError):
        _edit(conn, team, 'FR-001', title='Changed')
    assert requirements.by_ref(conn, team['alpha'])['FR-001']['title'] == 'Requirement FR-001'
    assert len(requirements.baseline_rows(conn, team['alpha'])) == 1


# ---------- traces and coverage (A7, A8) ----------

def _task(conn, team, title, status='open'):
    a = acct(conn, 'dev')
    n = tasks.create(conn, team['alpha'], a, a, title, 'x', START)['number']
    conn.execute("UPDATE project_task SET status = ? WHERE project_id = ? AND number = ?", (status, team['alpha']['id'], n))
    conn.commit()
    return n


def test_coverage_counts_done_tasks_and_lists_uncovered_first(team, conn):
    assert requirements.coverage(conn, team['alpha'])['baseline'] is None
    confirmed(conn, team, 'FR-001', 'FR-002', 'FR-003')
    propose(conn, team)
    done, closed, building = _task(conn, team, 'Export done', 'done'), _task(conn, team, 'Gave up', 'closed'), \
        _task(conn, team, 'Export PDF', 'building')
    for n, refs in ((done, ['FR-001']), (closed, ['FR-002']), (building, ['FR-003'])):
        requirements.set_task_traces(conn, team['alpha'], acct(conn, 'dev'), n, refs, '2026-11-23T09:00:00Z')
    conn.commit()
    cov = requirements.coverage(conn, team['alpha'])
    assert [(r['ref'], r['status']) for r in cov['requirements']] == [('FR-002', 'uncovered'), ('FR-003', 'building'),
                                                                     ('FR-001', 'built')]
    assert (cov['built'], cov['total']) == (1, 3)
    assert cov['requirements'][0]['tasks'][0]['status'] == 'closed'


def test_set_task_traces_replaces_the_edges(team, conn):
    confirmed(conn, team, 'FR-001', 'FR-002')
    n = _task(conn, team, 'Export')
    me = acct(conn, 'dev')
    assert requirements.set_task_traces(conn, team['alpha'], me, n, ['FR-001', 'FR-009'], 'x') == ['FR-001']
    requirements.set_task_traces(conn, team['alpha'], me, n, ['FR-002'], 'x')
    edges = conn.query("SELECT to_ref FROM knowledge_edge WHERE from_ref = ? AND rel = 'implements'", ('task:%d' % n,))
    assert [e['to_ref'] for e in edges] == ['node:2']


# ---------- the backlog (A10) ----------

BACKLOG = [{'title': 'Export orders as CSV', 'priority': 1, 'traces': ['FR-001']},
           {'title': 'Export orders as PDF', 'priority': 2, 'after': [1], 'traces': ['FR-002']},
           {'title': 'Email the export', 'after': [2], 'traces': ['FR-001', 'FR-002']}]


def backlog(conn, team, rows=BACKLOG, who='dev', **kw):
    return requirements.propose_backlog(conn, team['alpha'], acct(conn, who), role(conn, team, who), rows, START, **kw)


def test_a_dry_run_creates_nothing_and_a_real_run_creates_a_chain(team, conn):
    confirmed(conn, team, 'FR-001', 'FR-002')
    propose(conn, team)
    dry = backlog(conn, team)
    assert dry['dry_run'] and [t['position'] for t in dry['tasks']] == [1, 2, 3]
    assert conn.query_one("SELECT COUNT(*) AS n FROM project_task")['n'] == 0
    made = backlog(conn, team, dry_run=False, key='intake-1')['created']
    rows = [tasks.get(conn, team['alpha']['id'], n) for n in made]
    assert [r['assignee_id'] for r in rows] == [None, None, None]                   # pool tasks
    assert [tasks.depends_of(r) for r in rows] == [[], [made[0]], [made[1]]]
    assert rows[0]['priority'] == 1
    cov = requirements.coverage(conn, team['alpha'])
    assert {r['ref']: [t['number'] for t in r['tasks']] for r in cov['requirements']} == {
        'FR-001': [made[0], made[2]], 'FR-002': [made[1], made[2]]}
    assert backlog(conn, team, dry_run=False, key='intake-1') == {'dry_run': False, 'repeat': True, 'created': made}
    assert conn.query_one("SELECT COUNT(*) AS n FROM project_task")['n'] == 3


def test_one_bad_row_creates_none(team, conn):
    confirmed(conn, team, 'FR-001')
    propose(conn, team)
    record(conn, team, [req('FR-002')])
    assert 'FR-002 is not a confirmed' in err(backlog, conn, team, [BACKLOG[0], dict(BACKLOG[0], traces=['FR-002'])],
                                              dry_run=False)
    assert 'earlier tasks' in err(backlog, conn, team, [dict(BACKLOG[0], after=[1])], dry_run=False)
    assert 'no task T-99' in err(backlog, conn, team, [dict(BACKLOG[0], depends_on=[99])], dry_run=False)
    assert 'traces is a list' in err(backlog, conn, team, [{'title': 'No traces here'}], dry_run=False)
    # a failure in the middle of creating (an unknown assignee) rolls back the tasks made before it
    assert 'no account' in err(backlog, conn, team, [BACKLOG[0], dict(BACKLOG[0], assignee='ghost@example.com')],
                               dry_run=False)
    assert conn.query_one("SELECT COUNT(*) AS n FROM project_task")['n'] == 0


def test_backlog_rules(team, conn):
    assert 'no approved baseline' in err(backlog, conn, team, [BACKLOG[0]])
    confirmed(conn, team, 'FR-001')
    propose(conn, team)
    assert 'only developers' in err(backlog, conn, team, [BACKLOG[0]], who='viewer')
    assert 'Project Manager' in err(backlog, conn, team, [dict(BACKLOG[0], assignee='manager@example.com')],
                                    dry_run=False)
    made = backlog(conn, team, [dict(BACKLOG[0], assignee='dev@example.com')], who='owner', dry_run=False)['created']
    assert tasks.get(conn, team['alpha']['id'], made[0])['assignee_email'] == 'dev@example.com'


def test_create_without_commit_leaves_the_transaction_to_the_caller(team, conn):
    a = acct(conn, 'dev')
    tasks.create(conn, team['alpha'], a, a, 'First of two', 'x', START, commit=False)
    conn.rollback()
    assert tasks.get(conn, team['alpha']['id'], 1) is None
