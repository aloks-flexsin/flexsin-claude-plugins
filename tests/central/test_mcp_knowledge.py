"""Central service: the project memory tools over MCP (decision record 0013, mcp_knowledge.py)."""
from central import audit, mcp

from .test_mcp import ok, refused, rpc, token
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import clock, team  # noqa: F401  (fixtures)


def test_record_search_get_edit_link_and_supersede(team, conn, app):
    dev = token(conn, 'dev')
    made = ok(app, dev, 'record_knowledge', project='alpha', kind='access', title='Prod DB admin',
              fields={'system': 'Postgres prod', 'location': '1Password, vault Ops'}, owner='dev@example.com')
    assert made['ref'] == 'K-1' and made['owner'] == 'dev@example.com' and made['state'] == 'active'
    ok(app, dev, 'record_knowledge', project='alpha', kind='system', title='Postgres prod')
    linked = ok(app, dev, 'link_knowledge', project='alpha', **{'from': 'K-1', 'rel': 'about', 'to': 'K-2'})
    assert linked == {'from': 'node:1', 'rel': 'about', 'to': 'node:2', 'added': True}

    found = ok(app, token(conn, 'viewer'), 'search_knowledge', project='alpha', query='postgres', kind='access')
    assert [e['ref'] for e in found['entries']] == ['K-1']
    got = ok(app, token(conn, 'viewer'), 'get_knowledge', project='alpha', number=1)
    assert got['links']['out'][0]['label'] == 'K-2 Postgres prod'

    edited = ok(app, dev, 'edit_knowledge', project='alpha', number=1, reason='Rotated and moved', state='revoked')
    assert edited['state'] == 'revoked'
    assert ok(app, dev, 'get_knowledge', project='alpha', number=1)['history'][0]['reason'] == 'Rotated and moved'

    ok(app, dev, 'record_knowledge', project='alpha', kind='system', title='Postgres prod (Supabase)')
    old = ok(app, dev, 'supersede_knowledge', project='alpha', number=2, by=3, reason='Moved to Supabase')
    assert old['state'] == 'superseded' and old['superseded_by'] == 3

    assert audit.rows(conn, 'knowledge.record')[0]['detail']['via'] == 'mcp'
    assert [r['action'] for r in audit.rows(conn) if r['action'].startswith('mcp.') and 'knowledge' in r['action']] == [
        'mcp.record_knowledge', 'mcp.record_knowledge', 'mcp.link_knowledge', 'mcp.edit_knowledge',
        'mcp.record_knowledge', 'mcp.supersede_knowledge']


def test_a_secret_is_refused_and_nothing_is_stored(team, conn, app):
    out = refused(app, token(conn, 'dev'), 'record_knowledge', project='alpha', kind='access', title='AWS root',
                  body='api_key: sk-abcdefghijklmnopqrstuvwxyz123456')
    assert 'never keeps secrets' in str(out)
    assert conn.query_one('SELECT COUNT(*) AS n FROM knowledge_node')['n'] == 0


def test_viewers_read_but_do_not_record_and_strangers_see_nothing(team, conn, app):
    assert 'cannot record' in str(refused(app, token(conn, 'viewer'), 'record_knowledge', project='alpha', kind='note',
                                          title='x'))
    assert 'no project' in str(refused(app, token(conn, 'dev'), 'search_knowledge', project='beta'))
    assert 'no K-1' in str(refused(app, token(conn, 'dev'), 'get_knowledge', project='alpha', number=1))


def test_a_read_token_cannot_record(team, conn, app):
    refused(app, token(conn, 'dev', access='read'), 'record_knowledge', project='alpha', kind='note', title='x')


def test_the_knowledge_toolset_and_the_work_toolset(team, conn, app):
    assert {'search_knowledge', 'record_knowledge'} <= set(mcp.TOOLSETS['knowledge'])
    assert {'search_knowledge', 'get_knowledge', 'record_knowledge'} <= set(mcp.TOOLSETS['work'])
    tools = {t['name'] for t in rpc(app, token(conn, 'dev'), 'tools/list').get_json()['result']['tools']}
    assert {'search_knowledge', 'get_knowledge', 'record_knowledge', 'edit_knowledge', 'link_knowledge',
            'supersede_knowledge'} <= tools
