"""Central service: the project brief (decision record 0013, phase 3, knowledge_brief.py): what a newcomer reads first,
from recorded facts only, with the gaps that would hurt when someone leaves."""
import datetime

from central import accounts, knowledge, knowledge_brief

from .test_knowledge import acct, rec
from .test_mcp import ok, token
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, add, clock, team  # noqa: F401  (fixtures)


def refs(items):
    return [i['ref'] for i in items]


def test_an_empty_project_says_what_is_not_recorded(team, conn):
    b = knowledge_brief.brief(conn, team['alpha'], START)
    assert b['state']['last_deploy'] == 'NOT_RECORDED' and b['commitments'] == [] and b['gaps'] == []
    md = knowledge_brief.markdown(b)
    assert md.startswith('# Alpha: project brief') and 'last deploy: NOT_RECORDED' in md and '## Gaps\nNone found.' in md


def test_sections_order_and_gaps(team, conn):
    dev, manager = acct(conn, 'dev'), acct(conn, 'manager')
    add(team)
    late = rec(conn, team, kind='commitment', title='Invoice export for Acme', owner=dev,
               attrs={'client': 'Acme', 'due_on': '2026-11-20'})
    soon = rec(conn, team, kind='commitment', title='SSO for Beta', attrs={'due_on': '2026-12-01'})
    rec(conn, team, kind='commitment', title='Met already', state='met')
    why = rec(conn, team, title='Use Postgres', attrs={'reason': 'JSONB'})
    bare = rec(conn, team, title='Drop the cache')
    old = knowledge.record(conn, team['alpha'], dev, 'decision', 'Ancient choice', START - datetime.timedelta(days=200),
                           role='developer')
    db_access = rec(conn, team, kind='access', title='Prod DB admin', owner=dev,
                    attrs={'system': 'Postgres', 'location': '1Password, vault Ops, entry prod-db'})
    shared = rec(conn, team, kind='system', title='Supabase', owner=dev)
    knowledge.link(conn, team['alpha'], manager, 'manager', 'manager@example.com', 'holds', 'K-%d' % shared['number'],
                   START)
    nobody = rec(conn, team, kind='system', title='Status page')
    incident = rec(conn, team, kind='incident', title='Outage on Monday')

    b = knowledge_brief.brief(conn, team['alpha'], START)
    assert b['state']['open_tasks'] == 1 and b['state']['tasks'] == {'open': 1}
    assert refs(b['commitments']) == ['K-%d' % late['number'], 'K-%d' % soon['number']]
    assert b['commitments'][0]['overdue'] and not b['commitments'][1]['overdue']
    assert set(refs(b['decisions'])) == {'K-%d' % why['number'], 'K-%d' % bare['number']}       # 'Ancient' is too old
    assert 'K-%d' % old['number'] not in refs(b['decisions'])
    assert b['access'][0]['holders'] == ['dev@example.com']
    assert {s['title']: s['holders'] for s in b['systems']} == {'Supabase': ['dev@example.com', 'manager@example.com'],
                                                               'Status page': []}
    assert refs(b['incidents']) == ['K-%d' % incident['number']]
    gaps = {g['ref']: g['text'] for g in b['gaps']}
    assert gaps['K-%d' % soon['number']] == 'commitment SSO for Beta has no owner'
    assert gaps['K-%d' % bare['number']] == 'decision Drop the cache has no reason recorded'
    assert gaps['K-%d' % db_access['number']] == 'only dev@example.com holds access Prod DB admin'
    assert gaps['K-%d' % nobody['number']] == 'nobody here holds system Status page'
    assert 'K-%d' % shared['number'] not in gaps

    md = knowledge_brief.markdown(b)
    assert '- K-%d Invoice export for Acme (OVERDUE, due 2026-11-20, client Acme; owner dev@example.com)' % late['number'] in md
    assert '- K-%d Use Postgres: JSONB' % why['number'] in md and '1Password, vault Ops, entry prod-db' in md


def test_a_disabled_owner_is_a_gap(team, conn):
    dev = acct(conn, 'dev')
    item = rec(conn, team, kind='access', title='AWS console', owner=dev, attrs={'location': 'Vault, entry AWS root'})
    accounts.set_disabled(conn, dev['id'], True)
    gaps = {g['ref']: g['text'] for g in knowledge_brief.brief(conn, team['alpha'], START)['gaps']}
    assert gaps['K-%d' % item['number']] == 'AWS console is owned by dev@example.com, whose account is disabled'


def test_the_mcp_tool_and_the_claim_guidance(team, conn, app):
    rec(conn, team, title='Use Postgres', attrs={'reason': 'JSONB'})
    got = ok(app, token(conn, 'viewer'), 'project_brief', project='alpha')
    assert got['project']['slug'] == 'alpha' and got['decisions'][0]['title'] == 'Use Postgres'
    md = ok(app, token(conn, 'viewer'), 'project_brief', project='alpha', format='markdown')['markdown']
    assert 'Use Postgres: JSONB' in md
    from central import mcp, mcp_runner
    assert 'project_brief' in mcp.TOOLSETS['work'] and 'project_brief' in mcp.TOOLSETS['knowledge']
    assert 'project_brief' in mcp_runner.guidance('plan')['read_first']


def test_notes_are_listed_newest_first_as_one_line_snippets(team, conn):
    dev = acct(conn, 'dev')
    later = START + datetime.timedelta(hours=1)
    first = rec(conn, team, kind='note', title='First note', body='Short text.')
    second = knowledge.record(conn, team['alpha'], dev, 'note', 'Second note', later, body='word ' * 2500, role='developer')
    gone = rec(conn, team, kind='note', title='Replaced note', body='old')
    knowledge.supersede(conn, team['alpha'], dev, 'developer', gone['number'], first['number'], later, 'replaced')
    rec(conn, team, title='Use Postgres', attrs={'reason': 'JSONB'})              # a decision is not a note

    b = knowledge_brief.brief(conn, team['alpha'], later)
    assert refs(b['notes']) == ['K-%d' % second['number'], 'K-%d' % first['number']]      # changed last first; no superseded
    assert all('body' not in n for n in b['notes'])
    long, short = b['notes']
    assert len(long['snippet']) <= knowledge_brief.SNIPPET_CHARS and long['snippet'].endswith(knowledge_brief.ELLIPSIS)
    assert long['snippet'].startswith('word word word') and '\n' not in long['snippet']
    assert short['snippet'] == 'Short text.'
    assert b['gaps'] == []                                                                  # a note never makes a gap

    md = knowledge_brief.markdown(b)
    assert '## Notes\n- K-%d Second note: word word' % second['number'] in md
    assert '- K-%d First note: Short text.' % first['number'] in md
    assert md.index('## Incidents') < md.index('## Notes') < md.index('## Gaps')


def test_a_note_with_no_text_or_one_huge_word_still_reads_well(team, conn):
    bare = rec(conn, team, kind='note', title='Bare note')
    huge = rec(conn, team, kind='note', title='Huge word', body='y' * 500)
    spaced = rec(conn, team, kind='note', title='Spaced', body='  a\n\n# not a heading\n- not a list  ')
    b = knowledge_brief.brief(conn, team['alpha'], START)
    snippets = {n['title']: n['snippet'] for n in b['notes']}
    assert snippets['Bare note'] == ''
    assert len(snippets['Huge word']) == knowledge_brief.SNIPPET_CHARS
    assert snippets['Huge word'].endswith(knowledge_brief.ELLIPSIS)
    assert snippets['Spaced'] == 'a # not a heading - not a list'
    md = knowledge_brief.markdown(b).splitlines()
    assert '- K-%d Bare note' % bare['number'] in md                                        # no colon without a snippet
    assert '- K-%d Spaced: a # not a heading - not a list' % spaced['number'] in md
    assert not [line for line in md if line.startswith('# not')]
    assert huge['number'] > 0


def test_an_empty_project_has_an_empty_notes_section(team, conn):
    b = knowledge_brief.brief(conn, team['alpha'], START)
    assert b['notes'] == [] and '## Notes\nNone recorded.' in knowledge_brief.markdown(b)


def test_the_mcp_brief_carries_notes(team, conn, app):
    rec(conn, team, kind='note', title='The requirements', body='Goal: build a POC.')
    got = ok(app, token(conn, 'viewer'), 'project_brief', project='alpha')
    assert got['notes'][0]['title'] == 'The requirements' and got['notes'][0]['snippet'] == 'Goal: build a POC.'
    assert 'body' not in got['notes'][0]
    md = ok(app, token(conn, 'viewer'), 'project_brief', project='alpha', format='markdown')['markdown']
    assert 'The requirements: Goal: build a POC.' in md
