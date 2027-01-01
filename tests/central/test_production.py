"""Central service: the four production blockers of the MCP report (rate limits shared by every instance, a database
connection fit for Supabase's pooler, pinned dependencies, a smoke check a real client's way) and the logo."""
import datetime
import io
import os
import sys
import types

from central import brand, cli, db, mcp, mcpsmoke, oauth, ratelimit

from .test_access import new_client
from .test_mcp import rpc, token
from .test_repo_url import PW, conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

T0 = datetime.datetime(2026, 12, 4, 10, 0, 5, tzinfo=datetime.timezone.utc)


# ---------- 1. rate limits held in the database ----------

def test_the_database_counts_calls_so_every_instance_shares_the_limit(conn):
    for i in range(3):
        assert ratelimit.allow(conn, 'mcp', 'tok', 3, T0 + datetime.timedelta(seconds=i)) == (True, 0)
    allowed, wait = ratelimit.allow(conn, 'mcp', 'tok', 3, T0 + datetime.timedelta(seconds=10))
    assert allowed is False and wait == 45                       # until the minute ends (10:01:00)
    assert ratelimit.allow(conn, 'mcp', 'other', 3, T0) == (True, 0)             # keys and scopes are apart
    assert ratelimit.allow(conn, 'oauth-token', 'tok', 3, T0) == (True, 0)
    assert ratelimit.allow(conn, 'mcp', 'tok', 3, T0 + datetime.timedelta(minutes=1)) == (True, 0)   # a new minute
    rows = conn.query("SELECT * FROM rate_hit WHERE scope_key = 'mcp:tok' ORDER BY window_start")
    assert [r['hits'] for r in rows] == [4, 1]


def test_old_windows_are_pruned_and_a_missing_table_falls_back_to_memory(conn, monkeypatch):
    ratelimit.allow(conn, 'mcp', 'tok', 3, T0)
    monkeypatch.setattr(ratelimit, 'PRUNE_ONE_IN', 1)
    ratelimit.allow(conn, 'mcp', 'tok', 3, T0 + datetime.timedelta(hours=2))
    assert len(conn.query('SELECT * FROM rate_hit')) == 1
    conn.execute('DROP TABLE rate_hit')
    conn.commit()
    assert ratelimit.allow(conn, 'mcp', 'tok', 3, T0) == (True, 0)           # before init-db: as it was


def test_mcp_answers_429_even_when_the_next_call_lands_on_a_fresh_instance(app, team, conn, monkeypatch):
    raw = token(conn, 'dev')
    monkeypatch.setattr(mcp, 'CALL_LIMIT', 2)
    app.extensions.pop('mcp_rate_limiter', None)
    assert rpc(app, raw, 'ping').status_code == 200
    app.extensions.pop('mcp_rate_limiter', None)               # each call on a new instance with empty memory
    assert rpc(app, raw, 'ping').status_code == 200
    app.extensions.pop('mcp_rate_limiter', None)
    refused = rpc(app, raw, 'ping')
    assert refused.status_code == 429 and int(refused.headers['Retry-After']) >= 1


def test_oauth_token_requests_share_the_limit_too(app, monkeypatch):
    monkeypatch.setattr(oauth, 'TOKEN_LIMIT', 1)
    for _ in range(2):
        app.extensions.pop('oauth_limiter_token', None)
        resp = new_client(app).post('/oauth/token', data={'grant_type': 'authorization_code'})
    assert resp.status_code == 429


# ---------- 2. a connection Supabase's transaction pooler can serve ----------

def test_postgres_connections_use_no_prepared_statements(monkeypatch):
    seen = {}
    fake = types.ModuleType('psycopg')
    fake.connect = lambda target, **kwargs: seen.update(target=target, **kwargs) or object()
    rows = types.ModuleType('psycopg.rows')
    rows.dict_row = 'dict_row'
    monkeypatch.setitem(sys.modules, 'psycopg', fake)
    monkeypatch.setitem(sys.modules, 'psycopg.rows', rows)
    db.connect('postgresql://u:p@pooler.example:6543/postgres')
    assert seen['prepare_threshold'] is None and seen['row_factory'] == 'dict_row'


# ---------- 3. pinned dependencies ----------

def test_every_requirement_is_pinned_to_an_exact_version():
    path = os.path.join(os.path.dirname(db.__file__), 'requirements.txt')
    lines = [l.strip() for l in open(path, encoding='utf-8') if l.strip() and not l.startswith('#')]
    assert lines and all('==' in l for l in lines), [l for l in lines if '==' not in l]
    assert {l.split('==')[0].split('[')[0].lower() for l in lines} >= {'flask', 'psycopg', 'pywebpush', 'werkzeug'}


# ---------- 4. the smoke check, the way a client sees the service ----------

def through(app):
    def transport(method, url, body=None, headers=None):
        resp = new_client(app).open(url.replace('https://central.test', ''), method=method, json=body,
                                     headers=headers or {})
        return resp.status_code, {k.lower(): v for k, v in resp.headers.items()}, resp.get_data(as_text=True)
    return transport


def test_the_smoke_check_passes_against_a_working_service(app, team, conn):
    out = io.StringIO()
    code = mcpsmoke.main('https://central.test/', write=True, environ={'CENTRAL_MCP_TOKEN': token(conn, 'dev')},
                         out=out, transport=through(app))
    text = out.getvalue()
    assert code == 0, text
    for step in ('healthz', 'oauth metadata', 'resource metadata', '401 without a token', 'initialize', 'tools/list',
                 'whoami', 'list_projects', 'add_todo', 'set_todo_status'):
        assert 'PASS  ' + step in text, step
    assert conn.query_one("SELECT status FROM todo WHERE title LIKE 'MCP smoke check%'")['status'] == 'done'


def test_the_smoke_check_fails_loudly(app, team, conn):
    out = io.StringIO()
    assert mcpsmoke.main('https://central.test', environ={}, out=out, transport=through(app)) == 1
    assert 'FAIL  token: set CENTRAL_MCP_TOKEN' in out.getvalue()
    out = io.StringIO()
    assert mcpsmoke.main('https://central.test', environ={'CENTRAL_MCP_TOKEN': 'arm_wrong'}, out=out,
                         transport=through(app)) == 1
    assert 'FAIL  initialize' in out.getvalue()


def test_the_cli_runs_the_smoke_check_without_a_database(monkeypatch):
    seen = {}
    monkeypatch.setattr(mcpsmoke, 'main', lambda url, write, environ, out: seen.update(url=url, write=write) or 0)
    assert cli.main(['mcp-smoke', '--url', 'https://c.example', '--write'], environ={}) == 0
    assert seen == {'url': 'https://c.example', 'write': True}


# ---------- the logo ----------

def test_the_logo_is_served_at_the_root_and_named_in_server_info(app, team, conn):
    c = new_client(app)
    for path, kind in (('/favicon.ico', 'image/'), ('/icon.png', 'image/png'), ('/apple-touch-icon.png', 'image/png'),
                       ('/icon.svg', 'image/svg+xml')):
        resp = c.get(path)
        assert resp.status_code == 200 and resp.mimetype.startswith(kind), path
    info = rpc(app, token(conn, 'dev'), 'initialize', {'protocolVersion': '2025-06-18'}).get_json()['result']['serverInfo']
    assert info['title'] == 'Central: Auto-Runner' and info['name'] == 'flexsin-central'
    assert [i['mimeType'] for i in info['icons']] == ['image/png', 'image/svg+xml']
    assert info['icons'][0]['src'].endswith('/icon.png') and info['icons'][0]['src'].startswith('http')
    assert '<link rel="icon" href="/favicon.ico"' in c.get('/signin').get_data(as_text=True)


def test_the_brand_command_writes_the_icons(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(brand, 'make_icons', lambda logo, out_dir: seen.update(logo=logo, out=out_dir) or ['icon.png'])
    out = io.StringIO()
    assert cli.main(['brand', '--logo', 'logo.png'], environ={}, out=out) == 0
    assert seen['logo'] == 'logo.png' and seen['out'].endswith(os.path.join('static', 'brand'))
    assert 'wrote static/brand/icon.png' in out.getvalue()
