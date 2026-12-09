"""Central service: the project memory pages (decision record 0013, phases 3 and 4, knowledge_pages.py): the brief and
search, one entry, the forms that record, edit, relate and supersede, and who may use them."""
from central import audit, knowledge

from .test_access import post
from .test_knowledge import acct, rec
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import add, clock, team  # noqa: F401  (fixtures)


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
