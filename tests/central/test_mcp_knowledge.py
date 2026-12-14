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


# ---------- decisions an agent sends with its plan and its report (phase 2) ----------

def _agent_entries(conn):
    return conn.query("SELECT * FROM knowledge_node WHERE source = 'recorded' ORDER BY number")


def test_decisions_sent_with_the_plan_and_the_report_are_remembered_once(team, conn, app):
    from central import knowledge
    from .test_mcp_runner import ITEMS, PLAN, POLICY, PR, TESTS, claimed, new_task
    from .test_mcp_setup import set_up
    set_up(conn, team['alpha'])
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    choice = [{'title': 'Stream the CSV', 'reason': 'Exports reach 1 GB.'}]
    got = ok(app, raw, 'post_plan', project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS,
             policy=POLICY, decisions=choice)
    [e] = _agent_entries(conn)
    assert got['decisions'] == ['K-%d' % e['number']] and e['kind'] == 'decision' and '1 GB' in e['attrs']
    assert [(x['rel'], x['ref']) for x in knowledge.edges(conn, team['alpha'], 'node:%d' % e['number'])['out']] == \
        [('decided_in', 'task:%d' % n)]
    assert [r['detail'].get('via') for r in audit.rows(conn, 'knowledge.record')].count('mcp') == 1
    done = ok(app, raw, 'finish_task', project='alpha', number=n, claim=out['claim'], result='done', pr_url=PR,
              tests=TESTS, review={'reviewer': 'opus', 'findings': []}, decisions=choice + [{'title': 'Semicolons for Excel'}])
    assert done['status'] == 'done' and done['decisions'][0] == got['decisions'][0] and len(_agent_entries(conn)) == 2


def test_a_bad_decisions_list_refuses_the_call_before_anything_changes(team, conn, app):
    from .test_mcp_runner import ITEMS, PLAN, POLICY, claimed, new_task, row
    from .test_mcp_setup import set_up
    set_up(conn, team['alpha'])
    n = new_task(conn, team)
    raw, out = claimed(app, conn, team)
    args = dict(project='alpha', number=n, claim=out['claim'], plan=PLAN, items=ITEMS, policy=POLICY)
    assert 'title, reason' in str(refused(app, raw, 'post_plan', decisions=[{'why': 'x'}], **args))
    assert 'at most 20' in str(refused(app, raw, 'post_plan', decisions=[{'title': 't'}] * 21, **args))
    assert row(conn, team, n)['status'] == 'planning' and _agent_entries(conn) == []


# ---------- a repository's decision records (phase 5) ----------

def test_sync_decisions_adds_changes_and_leaves_alone(team, conn, app):
    from central import knowledge
    dev = token(conn, 'dev')
    adr = [{'path': 'docs/decisions/0001-postgres.md', 'title': 'Use Postgres', 'status': 'Accepted', 'body': 'JSONB.'},
           {'path': 'docs/decisions/0002-flask.md', 'title': 'Use Flask', 'status': 'Accepted', 'body': ''}]
    got = ok(app, dev, 'sync_decisions', project='alpha', records=adr)
    assert (got['added'], got['changed'], got['unchanged'], got['entries']) == (2, 0, 0, ['K-1', 'K-2'])
    again = ok(app, dev, 'sync_decisions', project='alpha', records=adr)
    assert (again['added'], again['changed'], again['unchanged']) == (0, 0, 2)
    adr[0] = dict(adr[0], status='Superseded by 0003')
    third = ok(app, dev, 'sync_decisions', project='alpha', records=adr)
    assert (third['added'], third['changed'], third['unchanged']) == (0, 1, 1)
    entry = knowledge.get(conn, team['alpha'], 1)
    assert entry['fields'] == {'status': 'Superseded by 0003'} and entry['history'][0]['reason'] == \
        'synced from docs/decisions/0001-postgres.md'
    assert [r['detail']['via'] for r in audit.rows(conn, 'knowledge.edit')] == ['sync']
    assert 'cannot' in str(refused(app, token(conn, 'viewer'), 'sync_decisions', project='alpha', records=adr))
    assert 'path, title' in str(refused(app, dev, 'sync_decisions', project='alpha', records=[{'title': 1}]))
    assert 'sync_decisions' in mcp.TOOLSETS['work']
