"""Central service: the project memory pages (decision record 0013, phases 3 and 4, knowledge_pages.py): the brief and
search, one entry, the forms that record, edit, relate and supersede, and who may use them."""
from central import audit, knowledge

from .test_access import post
from .test_knowledge import acct, rec
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, add, clock, team  # noqa: F401  (fixtures)


def page(team, who, path):
    resp = team['clients'][who].get(path)
    return resp.status_code, resp.get_data(as_text=True)


def test_the_page_shows_the_brief_and_searches(team, conn):
    rec(conn, team, title='Use Postgres', attrs={'reason': 'JSONB'})
    rec(conn, team, kind='commitment', title='Invoice export for Acme', attrs={'due_on': '2026-11-20'})
    status, html = page(team, 'viewer', '/projects/alpha/knowledge')
    assert status == 200 and 'Use Postgres' in html and 'Invoice export for Acme' in html and 'overdue' in html
    assert 'Record something' not in html                                  # viewers read only
    status, html = page(team, 'viewer', '/projects/alpha/knowledge?q=postgres&kind=decision')
    assert 'Found <span class="pill off">1</span>' in html
    status, html = page(team, 'dev', '/projects/alpha/knowledge')
    assert 'Record something' in html
    assert 'href="/projects/alpha/knowledge"' in page(team, 'viewer', '/projects/alpha/tasks')[1]   # the head button


def test_the_brief_as_markdown(team, conn):
    rec(conn, team, title='Use Postgres', attrs={'reason': 'JSONB'})
    resp = team['clients']['viewer'].get('/projects/alpha/knowledge/brief.md')
    assert resp.status_code == 200 and resp.mimetype == 'text/markdown'
    assert '- K-1 Use Postgres: JSONB' in resp.get_data(as_text=True)


def test_strangers_see_nothing(team, conn, app):
    from .test_access import new_client
    assert new_client(app).get('/projects/alpha/knowledge').status_code in (302, 404)


def test_record_edit_relate_and_supersede_through_the_forms(team, conn):
    n = add(team)
    dev = team['clients']['dev']
    assert page(team, 'dev', '/projects/alpha/knowledge/new?kind=access')[1].count('name="f_') == 4
    resp = post(dev, '/projects/alpha/knowledge/new', kind='access', title='Prod DB admin',
                f_location='password=hunter2hunter2', owner='dev@example.com')
    assert resp.status_code == 400 and 'never keeps secrets' in resp.get_data(as_text=True)
    resp = post(dev, '/projects/alpha/knowledge/new', kind='access', title='Prod DB admin',
                f_location='1Password, vault Ops', f_system='Postgres', owner='dev@example.com')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/projects/alpha/knowledge/1')
    status, html = page(team, 'viewer', '/projects/alpha/knowledge/1')
    assert status == 200 and '1Password, vault Ops' in html and 'owner dev@example.com' in html

    resp = post(dev, '/projects/alpha/knowledge/1/edit', title='Prod DB admin', f_location='Vault, entry prod',
                f_system='Postgres', owner='dev@example.com', state='active', reason='Moved to Vault')
    assert resp.status_code == 302
    assert 'Moved to Vault' in page(team, 'viewer', '/projects/alpha/knowledge/1')[1]

    assert post(dev, '/projects/alpha/knowledge/1/link', rel='about', to='T-%d' % n).status_code == 302
    assert 'about T-%d CSV export' % n in page(team, 'viewer', '/projects/alpha/knowledge/1')[1]
    assert post(dev, '/projects/alpha/knowledge/1/link', rel='about', to='T-99').status_code == 400

    post(dev, '/projects/alpha/knowledge/new', kind='access', title='Prod DB admin (Vault)', owner='dev@example.com')
    ask = post(dev, '/projects/alpha/knowledge/1/supersede', by='K-2', reason='Replaced')
    assert ask.status_code == 200 and knowledge.node(conn, team['alpha'], 1)['state'] == 'active'   # asks first
    assert post(dev, '/projects/alpha/knowledge/1/supersede', by='K-2', reason='Replaced', confirm='1').status_code == 302
    assert knowledge.node(conn, team['alpha'], 1)['state'] == 'superseded'
    assert [r['action'] for r in audit.rows(conn) if r['action'].startswith('knowledge.')] == [
        'knowledge.record', 'knowledge.edit', 'knowledge.link', 'knowledge.record', 'knowledge.supersede']


def test_viewers_cannot_post_and_others_cannot_change_what_is_not_theirs(team, conn):
    rec(conn, team, title='Use Postgres')
    viewer = team['clients']['viewer']
    for path in ('/projects/alpha/knowledge/new', '/projects/alpha/knowledge/1/edit', '/projects/alpha/knowledge/1/link',
                 '/projects/alpha/knowledge/1/supersede'):
        assert post(viewer, path, kind='note', title='x', reason='x', rel='about', to='T-1', by='1').status_code == 404
    assert page(team, 'viewer', '/projects/alpha/knowledge/new')[0] == 404
    rec(conn, team, who='manager', title='The manager’s note', kind='note')
    resp = post(team['clients']['dev'], '/projects/alpha/knowledge/2/edit', title='Mine now', reason='x')
    assert resp.status_code == 403 and knowledge.node(conn, team['alpha'], 2)['title'] == 'The manager’s note'
    assert 'Edit</a>' not in page(team, 'dev', '/projects/alpha/knowledge/2')[1]
    assert acct(conn, 'dev') is not None


# ---------- the Requirements tab (decision record 0015) ----------

def _record(conn, team, rows):
    from central import requirements
    return requirements.record_requirements(conn, team['alpha'], acct(conn, 'dev'), 'developer', rows, START)


def _manual(conn, team):
    from central import projects
    projects.set_autonomy(conn, team['alpha']['id'], 'manual')
    conn.commit()


def _propose(conn, team):
    from central import projects, requirements
    return requirements.propose_baseline(conn, projects.get_by_slug(conn, 'alpha'), acct(conn, 'dev'), 'developer', START)


def test_the_requirements_tab_lists_every_requirement_and_filters_by_finding(team, conn):
    status, html = page(team, 'viewer', '/projects/alpha/requirements')
    assert status == 200 and 'No requirements yet' in html and 'No baseline yet' in html and 'Coverage starts' in html
    assert 'href="/projects/alpha/requirements"' in page(team, 'viewer', '/projects/alpha/tasks')[1]     # the tab
    rows = [{'ref': 'FR-%03d' % i, 'title': 'Requirement number %d' % i, 'finding': 'missing' if i % 3 == 0 else 'covered'}
            for i in range(1, 61)]
    _record(conn, team, rows)
    status, html = page(team, 'viewer', '/projects/alpha/requirements')
    assert html.count('data-ref="') == 60 and 'FR-060' in html
    status, html = page(team, 'viewer', '/projects/alpha/requirements?finding=missing')
    assert html.count('data-ref="') == 20 and 'data-ref="FR-001"' not in html and 'data-ref="FR-003"' in html
    status, html = page(team, 'viewer', '/projects/alpha/requirements?finding=contradiction')
    assert 'No requirements with finding: contradiction' in html


def test_strangers_get_404_on_the_requirements_tab(team, conn, app):
    from central import accounts
    from .test_access import PW, signed_in
    accounts.create(conn, 'stranger@example.com', PW)
    assert signed_in(app, 'stranger@example.com').get('/projects/alpha/requirements').status_code == 404


def test_a_manager_approves_a_draft_baseline_on_the_tab(team, conn):
    from central import requirements
    _manual(conn, team)
    _record(conn, team, [{'ref': 'FR-001', 'title': 'Users export orders', 'state': 'confirmed'}])
    _propose(conn, team)
    status, html = page(team, 'dev', '/projects/alpha/requirements')
    assert 'Waiting for a manager' in html and 'Approve v1' not in html
    assert post(team['clients']['dev'], '/projects/alpha/requirements/baseline/1/approve').status_code == 403
    assert team['clients']['manager'].post('/projects/alpha/requirements/baseline/1/approve').status_code == 400
    assert requirements.draft(conn, team['alpha']) is not None
    status, html = page(team, 'manager', '/projects/alpha/requirements')
    assert 'Approve v1' in html
    resp = post(team['clients']['manager'], '/projects/alpha/requirements/baseline/1/approve')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/projects/alpha/requirements#baseline')
    status, html = page(team, 'viewer', '/projects/alpha/requirements')
    assert 'Approved' in html and 'approved by manager@example.com' in html and 'in baseline v1' in html
    assert audit.rows(conn, 'baseline.approve')[0]['detail']['via'] == 'page'
    assert post(team['clients']['manager'], '/projects/alpha/requirements/baseline/9/approve').status_code == 404


def test_an_auto_approved_baseline_and_coverage_on_the_tab(team, conn):
    from central import requirements, tasks
    _record(conn, team, [{'ref': 'FR-%03d' % i, 'title': 'Requirement %d' % i, 'state': 'confirmed'} for i in (1, 2, 3)])
    _propose(conn, team)
    dev = acct(conn, 'dev')
    done = tasks.create(conn, team['alpha'], dev, dev, 'Export orders', 'x', START)['number']
    other = tasks.create(conn, team['alpha'], dev, dev, 'Refunds export', 'x', START)['number']
    conn.execute("UPDATE project_task SET status = 'done' WHERE number IN (?, ?)", (done, other))
    for n, ref in ((done, 'FR-001'), (other, 'FR-002')):
        requirements.set_task_traces(conn, team['alpha'], dev, n, [ref], 'x')
    conn.commit()
    status, html = page(team, 'viewer', '/projects/alpha/requirements')
    assert 'approved by auto' in html and '2 of 3 requirements built' in html
    assert html.index('data-coverage="FR-003"') < html.index('data-coverage="FR-001"')     # uncovered first
    assert 'No task yet' in html


def test_notes_show_on_the_page_and_in_the_markdown_as_snippets(team, conn):
    status, html = page(team, 'viewer', '/projects/alpha/knowledge')
    assert status == 200 and 'Notes <span class="pill off">0</span>' in html and 'No notes recorded.' in html
    rec(conn, team, kind='note', title='The requirements', body='start ' + 'filler ' * 500 + 'TAILMARK')
    status, html = page(team, 'viewer', '/projects/alpha/knowledge')
    assert 'Notes <span class="pill off">1</span>' in html and 'No notes recorded.' not in html
    assert 'K-1 The requirements' in html and 'href="/projects/alpha/knowledge/1"' in html
    assert 'start filler filler' in html and 'TAILMARK' not in html                        # a snippet, not the whole text
    resp = team['clients']['viewer'].get('/projects/alpha/knowledge/brief.md')
    md = resp.get_data(as_text=True)
    assert '## Notes\n- K-1 The requirements: start filler filler' in md and 'TAILMARK' not in md


def test_a_note_cannot_put_markup_on_the_page(team, conn):
    rec(conn, team, kind='note', title='<b>bold</b> title', body='<script>alert(1)</script> text')
    status, html = page(team, 'viewer', '/projects/alpha/knowledge')
    assert status == 200 and '<script>alert(1)</script>' not in html and '&lt;script&gt;alert(1)&lt;/script&gt;' in html
    assert '<b>bold</b>' not in html and '&lt;b&gt;bold&lt;/b&gt; title' in html
