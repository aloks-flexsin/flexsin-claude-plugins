"""Central service: project memory (decision record 0013, knowledge.py): kinds and fields, the secret guard, refs and
relations, edits with history, supersede, search and who may do what."""
import datetime

import pytest

from central import accounts, audit, knowledge, projects, tasks

from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

LATER = START + datetime.timedelta(hours=1)


def acct(conn, who):
    return accounts.find_by_email(conn, '%s@example.com' % who)


def role(conn, team, who):
    return projects.effective_role(conn, team['alpha'], acct(conn, who))


def rec(conn, team, who='dev', kind='decision', title='Use Postgres', **kw):
    kw.setdefault('role', role(conn, team, who))
    return knowledge.record(conn, team['alpha'], acct(conn, who), kind, title, START, **kw)


def err(fn, *args, **kwargs):
    with pytest.raises(knowledge.KnowledgeError) as e:
        fn(*args, **kwargs)
    return str(e.value)


# ---------- recording ----------

def test_a_decision_is_numbered_per_project_with_its_fields_and_audited(team, conn):
    a = rec(conn, team, body='We need JSON columns.', attrs={'reason': 'JSONB', 'alternatives': 'MySQL'})
    b = rec(conn, team, kind='note', title='Second')
    assert (a['number'], b['number']) == (1, 2)
    v = knowledge.view(a)
    assert v['ref'] == 'K-1' and v['fields'] == {'alternatives': 'MySQL', 'reason': 'JSONB'} and v['state'] == 'active'
    assert v['created_by'] == 'dev@example.com' and v['source'] == 'recorded'
    rows = audit.rows(conn, 'knowledge.record')
    assert [r['detail']['number'] for r in rows] == [1, 2] and rows[0]['project_id'] == team['alpha']['id']


def test_kinds_fields_states_and_dates_are_checked(team, conn):
    assert 'kind is one of' in err(rec, conn, team, kind='rumour')
    assert 'no field' in err(rec, conn, team, attrs={'colour': 'red'})
    assert 'is one of' in err(rec, conn, team, kind='commitment', state='maybe')
    assert 'yyyy-mm-dd' in err(rec, conn, team, kind='commitment', attrs={'due_on': '2026-02-30'})
    assert 'title is required' in err(rec, conn, team, title='  ')
    c = rec(conn, team, kind='commitment', title='Invoice export for Acme', attrs={'client': 'Acme', 'due_on': '2026-12-20'})
    assert c['state'] == 'open'


def test_an_access_item_never_holds_a_secret(team, conn):
    assert 'never keeps secrets' in err(rec, conn, team, kind='access', title='Prod DB', body='password=hunter2hunter2')
    assert 'never keeps secrets' in err(rec, conn, team, kind='access', title='AWS',
                                        attrs={'location': 'AKIAABCDEFGHIJKLMNOP'})
    ok = rec(conn, team, kind='access', title='Prod DB admin', owner=acct(conn, 'dev'),
             attrs={'system': 'Postgres prod', 'location': '1Password, vault Ops, entry Prod DB', 'rotate_on': '2027-03-01'})
    assert ok['owner_email'] == 'dev@example.com'
    assert conn.query_one("SELECT COUNT(*) AS n FROM knowledge_node WHERE kind = 'access'")['n'] == 1


def test_a_secret_in_any_other_kind_is_redacted(team, conn):
    n = rec(conn, team, kind='incident', title='Deploy broke', body='the log showed token=abc123secretvalue in the URL')
    assert 'abc123secretvalue' not in n['body'] and '[redacted]' in n['body']


def test_the_owner_must_see_the_project(team, conn):
    accounts.create(conn, 'stranger@example.com', 'a long enough password 1')
    assert 'not a member' in err(rec, conn, team, owner=acct(conn, 'stranger'))


def test_only_developers_and_above_record(team, conn):
    assert 'cannot record' in err(rec, conn, team, who='viewer')
    assert rec(conn, team, who='manager')['number'] == 1


def test_a_derived_node_is_made_once_per_source(team, conn):
    first = knowledge.record(conn, team['alpha'], None, 'decision', 'Plan approved', START, source='derived',
                             source_ref='task:1:plan')
    again = knowledge.record(conn, team['alpha'], None, 'decision', 'Plan approved', LATER, source='derived',
                             source_ref='task:1:plan')
    assert first['id'] == again['id'] and len(audit.rows(conn, 'knowledge.record')) == 1
    assert 'source_ref' in err(knowledge.record, conn, team['alpha'], None, 'note', 'x', START, source='derived')


# ---------- refs and relations ----------

def test_refs_resolve_to_things_of_the_project(team, conn):
    dev = acct(conn, 'dev')
    t = tasks.create(conn, team['alpha'], dev, dev, 'CSV export', 'x', START)
    rec(conn, team)
    p = team['alpha']
    assert knowledge.resolve_ref(conn, p, 'K-1') == 'node:1'
    assert knowledge.resolve_ref(conn, p, 't-%d' % t['number']) == 'task:%d' % t['number']
    assert knowledge.resolve_ref(conn, p, 'dev@example.com') == 'account:' + dev['id']
    assert 'does not exist' in err(knowledge.resolve_ref, conn, p, 'K-9')
    assert 'not a ref' in err(knowledge.resolve_ref, conn, p, 'whatever')
    assert 'not a member' in err(knowledge.resolve_ref, conn, p, 'nobody@example.com')


def test_record_with_links_and_read_them_from_both_ends(team, conn):
    dev = acct(conn, 'dev')
    t = tasks.create(conn, team['alpha'], dev, dev, 'CSV export', 'x', START)
    rec(conn, team, kind='system', title='Postgres prod')
    d = rec(conn, team, links=[('about', 'T-%d' % t['number']), ('depends_on', 'K-1')])
    got = knowledge.get(conn, team['alpha'], d['number'])
    assert got['links']['out'] == [{'rel': 'about', 'ref': 'task:1', 'label': 'T-1 CSV export'},
                                   {'rel': 'depends_on', 'ref': 'node:1', 'label': 'K-1 Postgres prod'}]
    assert knowledge.get(conn, team['alpha'], 1)['links']['in'][0]['ref'] == 'node:2'


def test_link_needs_an_entry_at_one_end_and_adds_once(team, conn):
    rec(conn, team, kind='system', title='Stripe')
    p, dev = team['alpha'], acct(conn, 'dev')
    r = role(conn, team, 'dev')
    out = knowledge.link(conn, p, dev, r, 'dev@example.com', 'owns', 'K-1', START)
    assert out['added'] is True and out['to'] == 'node:1'
    assert knowledge.link(conn, p, dev, r, 'dev@example.com', 'owns', 'K-1', START)['added'] is False
    assert len(audit.rows(conn, 'knowledge.link')) == 1
    t = tasks.create(conn, p, dev, dev, 'x', 'x', START)
    assert 'one end must be' in err(knowledge.link, conn, p, dev, r, 'dev@example.com', 'owns', 'T-%d' % t['number'], START)
    assert 'rel is one of' in err(knowledge.link, conn, p, dev, r, 'K-1', 'likes', 'dev@example.com', START)
    assert 'cannot link' in err(knowledge.link, conn, p, acct(conn, 'viewer'), role(conn, team, 'viewer'),
                                'K-1', 'about', 'dev@example.com', START)


# ---------- edits, history, supersede ----------

def test_an_edit_keeps_the_earlier_version_with_its_reason(team, conn):
    rec(conn, team, kind='commitment', title='Export for Acme', attrs={'client': 'Acme', 'due_on': '2026-12-20'})
    p, dev, r = team['alpha'], acct(conn, 'dev'), role(conn, team, 'dev')
    assert 'reason' in err(knowledge.edit, conn, p, dev, r, 1, LATER, '', state='met')
    row = knowledge.edit(conn, p, dev, r, 1, LATER, 'Delivered on the 18th', state='met', attrs={'due_on': ''})
    assert row['state'] == 'met' and knowledge.view(row)['fields'] == {'client': 'Acme'}
    hist = knowledge.get(conn, p, 1)['history']
    assert len(hist) == 1 and hist[0]['state'] == 'open' and hist[0]['reason'] == 'Delivered on the 18th'
    assert hist[0]['fields']['due_on'] == '2026-12-20' and hist[0]['changed_by'] == 'dev@example.com'
    assert 'nothing to change' in err(knowledge.edit, conn, p, dev, r, 1, LATER, 'again', state='met')
    assert audit.rows(conn, 'knowledge.edit')[0]['detail']['changed'] == ['attrs', 'state']


def test_who_may_change_an_entry(team, conn):
    rec(conn, team, who='manager', title='Managers note', kind='note')
    p = team['alpha']
    accounts.create(conn, 'dev2@example.com', 'a long enough password 1')
    projects.add_member(conn, p['id'], 'dev2@example.com', 'developer', START.isoformat())
    dev2 = acct(conn, 'dev2')
    assert 'cannot change' in err(knowledge.edit, conn, p, dev2, 'developer', 1, LATER, 'x', title='Mine now')
    knowledge.edit(conn, p, acct(conn, 'manager'), 'manager', 1, LATER, 'dev2 keeps it', owner=dev2)
    assert knowledge.edit(conn, p, dev2, 'developer', 1, LATER, 'typo', title='Managers note.')['title'] == 'Managers note.'
    derived = knowledge.record(conn, p, None, 'incident', 'Deploy failed', START, source='derived', source_ref='deploy:1')
    assert 'cannot change' in err(knowledge.edit, conn, p, acct(conn, 'dev'), 'developer', derived['number'], LATER,
                                  'x', state='resolved')
    assert knowledge.edit(conn, p, acct(conn, 'owner'), 'owner', derived['number'], LATER, 'fixed',
                          state='resolved')['state'] == 'resolved'


def test_supersede_replaces_without_deleting(team, conn):
    rec(conn, team, title='Host on Heroku')
    rec(conn, team, title='Host on Vercel')
    p, dev, r = team['alpha'], acct(conn, 'dev'), role(conn, team, 'dev')
    assert 'itself' in err(knowledge.supersede, conn, p, dev, r, 1, 1, LATER, 'x')
    old = knowledge.supersede(conn, p, dev, r, 1, 2, LATER, 'Heroku free tier ended')
    assert old['state'] == 'superseded' and old['superseded_by'] == 2
    assert knowledge.get(conn, p, 2)['links']['out'] == [{'rel': 'supersedes', 'ref': 'node:1', 'label': 'K-1 Host on Heroku'}]
    assert 'already superseded' in err(knowledge.supersede, conn, p, dev, r, 1, 2, LATER, 'x')
    assert 'superseded by K-2' in err(knowledge.edit, conn, p, dev, r, 1, LATER, 'x', title='y')
    assert [n['number'] for n in knowledge.search(conn, p)] == [2]
    assert {n['number'] for n in knowledge.search(conn, p, include_superseded=True)} == {1, 2}


# ---------- search ----------

def test_search_by_words_kind_state_and_owner(team, conn):
    dev = acct(conn, 'dev')
    rec(conn, team, kind='system', title='Stripe payments', attrs={'url': 'https://dashboard.stripe.com'}, owner=dev)
    rec(conn, team, kind='commitment', title='Monthly report', attrs={'client': 'Acme'})
    rec(conn, team, title='Retry payments on 5xx', body='Stripe returns 502 sometimes.')
    p = team['alpha']
    assert [n['number'] for n in knowledge.search(conn, p, 'stripe')] == [3, 1]
    assert [n['number'] for n in knowledge.search(conn, p, 'stripe retry')] == [3]
    assert [n['number'] for n in knowledge.search(conn, p, 'dashboard')] == [1]          # fields are searched too
    assert [n['number'] for n in knowledge.search(conn, p, kind='commitment', state='open')] == [2]
    assert [n['number'] for n in knowledge.search(conn, p, owner=dev)] == [1]
    assert knowledge.search(conn, p, '100%_') == knowledge.search(conn, p, '100')
