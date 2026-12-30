"""OAuth for hosted MCP connectors (MCP pivot, phase 4): claude.ai or Claude Desktop registers itself, the person signs
in and allows it, and the code becomes an `arm_` MCP token with a rotating refresh token. PKCE S256 is required;
codes work once; a refresh token used twice ends the whole sign-in."""
import base64
import hashlib
import html
import re
import urllib.parse

from central import audit, oauth

from .test_access import new_client, post
from .test_mcp import ok, rpc
from .test_repo_url import conn, world  # noqa: F401  (fixtures)
from .test_tasks import START, clock, team  # noqa: F401  (fixtures)

CALLBACK = 'https://claude.ai/api/mcp/auth_callback'
VERIFIER = 'v' * 20 + 'erifier-0123456789-abcdefghijklmnop'
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b'=').decode()


def register(app, **extra):
    body = dict({'client_name': 'Claude', 'redirect_uris': [CALLBACK]}, **extra)
    return new_client(app).post('/oauth/clients', json=body)


def params(client_id, **extra):
    return dict({'response_type': 'code', 'client_id': client_id, 'redirect_uri': CALLBACK, 'state': 'xyz',
                 'code_challenge': CHALLENGE, 'code_challenge_method': 'S256',
                 'resource': 'https://localhost/mcp'}, **extra)


def query(location):
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(location).query))


def allow(client, client_id, access='full', decision='allow', **extra):
    form = params(client_id, **extra)
    form.update(access=access, decision=decision)
    return post(client, '/oauth/authorize', **form)


def exchange(app, client_id, code, verifier=VERIFIER):
    return new_client(app).post('/oauth/token', data={'grant_type': 'authorization_code', 'code': code,
                                                     'redirect_uri': CALLBACK, 'client_id': client_id,
                                                     'code_verifier': verifier})


def refresh(app, client_id, token):
    return new_client(app).post('/oauth/token', data={'grant_type': 'refresh_token', 'refresh_token': token,
                                                     'client_id': client_id})


def sent_to(resp):
    """The address the answer to the consent form takes the browser to."""
    page = resp.get_data(as_text=True)
    assert resp.status_code == 200 and resp.headers['Cache-Control'] == 'no-store', page
    return html.unescape(re.search(r'<meta http-equiv="refresh" content="0;url=([^"]+)">', page).group(1))


def connect(app, team, who='owner', access='full'):
    client_id = register(app).get_json()['client_id']
    resp = allow(team['clients'][who], client_id, access=access)
    assert sent_to(resp).startswith(CALLBACK)
    got = query(sent_to(resp))
    assert got['state'] == 'xyz'
    out = exchange(app, client_id, got['code'])
    assert out.status_code == 200, out.get_json()
    return client_id, out.get_json()


# ---------- discovery ----------

def test_the_mcp_401_points_to_the_metadata_and_the_metadata_to_the_endpoints(app):
    resp = new_client(app).post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})
    assert resp.status_code == 401
    assert 'resource_metadata="http' in resp.headers['WWW-Authenticate']
    assert '//localhost/.well-known/oauth-protected-resource/mcp"' in resp.headers['WWW-Authenticate']
    res = new_client(app).get('/.well-known/oauth-protected-resource/mcp').get_json()
    base = res['authorization_servers'][0]
    assert base.endswith('//localhost') and res['resource'] == base + '/mcp'
    meta = new_client(app).get('/.well-known/oauth-authorization-server').get_json()
    assert meta['authorization_endpoint'] == base + '/oauth/authorize'
    assert meta['token_endpoint'] == base + '/oauth/token'
    assert meta['registration_endpoint'] == base + '/oauth/clients'
    assert meta['code_challenge_methods_supported'] == ['S256']


# ---------- registration ----------

def test_a_public_client_registers_with_safe_redirects_only(app, conn):
    resp = register(app)
    assert resp.status_code == 201
    out = resp.get_json()
    assert out['client_id'].startswith('mcc_') and out['token_endpoint_auth_method'] == 'none'
    assert register(app, redirect_uris=['http://127.0.0.1:6274/callback']).status_code == 201
    for bad in (['http://evil.example/cb'], ['https://claude.ai/cb#x'], ['https://user@claude.ai/cb'], [], 'x'):
        r = register(app, redirect_uris=bad)
        assert r.status_code == 400 and r.get_json()['error'] == 'invalid_redirect_uri', bad
    assert register(app, token_endpoint_auth_method='client_secret_basic').get_json()['error'] == 'invalid_client_metadata'
    assert audit.rows(conn, 'oauth.client.register')


# ---------- authorization ----------

def test_a_client_may_register_the_six_redirects_the_gemini_app_sends(app):
    six = ['https://oauth-redirect%s.googleusercontent.com/%s/user_bound_custom-mcp-0123456789abcdef01234567' % (host, path)
           for host in ('', '-sandbox', '-test') for path in 'ra']
    r = register(app, client_name='Gemini', redirect_uris=six)
    assert r.status_code == 201 and r.get_json()['redirect_uris'] == six
    r = register(app, redirect_uris=['https://a.test/%d' % n for n in range(oauth.MAX_REDIRECTS + 1)])
    assert r.status_code == 400 and r.get_json()['error'] == 'invalid_redirect_uri'


def test_signed_out_people_sign_in_first_and_come_back(team, app):
    client_id = register(app).get_json()['client_id']
    path = '/oauth/authorize?' + urllib.parse.urlencode(params(client_id))
    resp = new_client(app).get(path)
    assert resp.status_code == 302 and '/signin?next=' in resp.headers['Location']
    page = team['clients']['owner'].get(path).get_data(as_text=True)
    assert 'Claude' in page and 'claude.ai' in page and 'name="decision" value="allow"' in page


def test_sign_in_returns_only_to_this_site():
    assert oauth_safe('/oauth/authorize?client_id=x') == '/oauth/authorize?client_id=x'
    for bad in ('//evil.example/x', 'https://evil.example/', '/\\evil', '/a\nb'):
        assert oauth_safe(bad) is None, bad


def oauth_safe(value):
    from central import ui
    return ui.safe_next(value)


def test_a_bad_client_or_redirect_shows_an_error_page_and_never_redirects(team, app):
    client_id = register(app).get_json()['client_id']
    owner = team['clients']['owner']
    for args in (params('mcc_unknown'), params(client_id, redirect_uri='https://evil.example/cb')):
        resp = owner.get('/oauth/authorize?' + urllib.parse.urlencode(args))
        assert resp.status_code == 400 and 'cannot connect' in resp.get_data(as_text=True)


def test_a_request_without_pkce_goes_back_with_an_error(team, app):
    client_id = register(app).get_json()['client_id']
    resp = team['clients']['owner'].get('/oauth/authorize?' + urllib.parse.urlencode(
        params(client_id, code_challenge_method='plain')))
    assert resp.status_code == 302 and query(resp.headers['Location'])['error'] == 'invalid_request'
    same = team['clients']['owner'].get('/oauth/authorize?' + urllib.parse.urlencode(
        params(client_id, resource='http://localhost/mcp/')))                # scheme and a trailing slash do not matter
    assert same.status_code == 200
    other = team['clients']['owner'].get('/oauth/authorize?' + urllib.parse.urlencode(
        params(client_id, resource='https://elsewhere.example/mcp')))
    assert query(other.headers['Location'])['error'] == 'invalid_target'


def test_deny_goes_back_with_access_denied(team, app, conn):
    client_id = register(app).get_json()['client_id']
    resp = allow(team['clients']['owner'], client_id, decision='deny')
    assert query(sent_to(resp)) == {'error': 'access_denied', 'error_description': 'the person said no',
                                               'state': 'xyz'}
    assert audit.rows(conn, 'oauth.authorize')[-1]['detail']['decision'] == 'deny'


def test_the_answer_is_a_page_that_goes_back_and_no_page_loosens_form_action(team, app):
    # Browsers apply CSP form-action to every redirect after a form POST, also the client's own next one (the Gemini
    # app's callback redirects again), so the answer is not a 302.
    back = 'https://oauth-redirect.googleusercontent.com/r/x?a=1'
    client_id = register(app, redirect_uris=[back]).get_json()['client_id']
    owner = team['clients']['owner']
    page = owner.get('/oauth/authorize?' + urllib.parse.urlencode(params(client_id, redirect_uri=back)))
    assert page.status_code == 200 and "form-action 'self';" in page.headers['Content-Security-Policy']
    resp = allow(owner, client_id, redirect_uri=back, state='a"><script>&b')
    assert 'Location' not in resp.headers and "form-action 'self';" in resp.headers['Content-Security-Policy']
    assert sent_to(resp).startswith(back + '&code=') and query(sent_to(resp))['state'] == 'a"><script>&b'
    assert '<script>&b' not in resp.get_data(as_text=True)


def test_allowing_needs_the_pages_csrf_token(team, app):
    client_id = register(app).get_json()['client_id']
    form = dict(params(client_id), access='full', decision='allow')
    assert team['clients']['owner'].post('/oauth/authorize', data=form).status_code == 400


# ---------- tokens ----------

def test_the_code_becomes_a_working_mcp_token_once(team, app, conn):
    client_id, out = connect(app, team)
    assert out['access_token'].startswith('arm_') and out['refresh_token'].startswith('amr_')
    assert out['token_type'] == 'Bearer' and out['scope'] == 'mcp:full'
    assert ok(app, out['access_token'], 'whoami')['email'] == 'owner@example.com'
    row = conn.query_one('SELECT * FROM mcp_token WHERE prefix = ?', (out['access_token'][:12],))
    assert row['name'] == 'Claude (connected app)' and row['access'] == 'full'
    code = audit.rows(conn, 'oauth.token')
    assert code[-1]['detail']['grant'] == 'authorization_code'
    stored = [dict(r) for r in conn.query('SELECT * FROM oauth_refresh')]
    assert out['refresh_token'] not in str(stored)                  # only the hash


def test_a_code_works_once_and_needs_the_verifier(team, app):
    client_id = register(app).get_json()['client_id']
    code = query(sent_to(allow(team['clients']['owner'], client_id)))['code']
    bad = exchange(app, client_id, code, verifier='w' * 50)
    assert bad.status_code == 400 and bad.get_json()['error'] == 'invalid_grant'
    again = exchange(app, client_id, code)                          # the failed try used it up
    assert again.get_json()['error'] == 'invalid_grant'
    other = register(app).get_json()['client_id']
    code2 = query(sent_to(allow(team['clients']['owner'], client_id)))['code']
    assert exchange(app, other, code2).get_json()['error'] == 'invalid_grant'


def test_a_code_expires(team, app, clock):
    import datetime
    client_id = register(app).get_json()['client_id']
    code = query(sent_to(allow(team['clients']['owner'], client_id)))['code']
    clock.now = START + datetime.timedelta(minutes=oauth.CODE_MINUTES + 1)
    assert exchange(app, client_id, code).get_json()['error'] == 'invalid_grant'


def test_read_scope_gives_a_read_only_token(team, app):
    client_id = register(app).get_json()['client_id']
    owner = team['clients']['owner']
    page = owner.get('/oauth/authorize?' + urllib.parse.urlencode(params(client_id, scope='mcp:read')))
    assert 'value="full"' not in page.get_data(as_text=True)
    resp = allow(owner, client_id, access='full', scope='mcp:read')       # asking for more is cut down to read
    out = exchange(app, client_id, query(sent_to(resp))['code']).get_json()
    assert out['scope'] == 'mcp:read'


def test_refresh_rotates_and_a_reused_refresh_token_ends_the_sign_in(team, app):
    client_id, first = connect(app, team)
    second = refresh(app, client_id, first['refresh_token'])
    assert second.status_code == 200
    second = second.get_json()
    assert second['access_token'] != first['access_token'] and second['refresh_token'] != first['refresh_token']
    assert rpc(app, first['access_token'], 'tools/list').status_code == 401       # the old token is retired
    assert rpc(app, second['access_token'], 'tools/list').status_code == 200
    reuse = refresh(app, client_id, first['refresh_token'])
    assert reuse.status_code == 400 and reuse.get_json()['error'] == 'invalid_grant'
    assert rpc(app, second['access_token'], 'tools/list').status_code == 401      # the whole sign-in ended
    assert refresh(app, client_id, second['refresh_token']).get_json()['error'] == 'invalid_grant'


def test_revoking_the_token_on_my_tokens_stops_the_refresh(team, app, conn):
    client_id, out = connect(app, team)
    conn.execute("UPDATE mcp_token SET revoked_at = '2026-11-23T09:00:00Z' WHERE prefix = ?", (out['access_token'][:12],))
    conn.commit()
    assert refresh(app, client_id, out['refresh_token']).get_json()['error'] == 'invalid_grant'


def test_unknown_grant_types_and_clients_are_refused(app):
    c = new_client(app)
    assert c.post('/oauth/token', data={'grant_type': 'password'}).get_json()['error'] == 'unsupported_grant_type'
    r = c.post('/oauth/token', data={'grant_type': 'authorization_code', 'client_id': 'nope', 'code': 'x'})
    assert r.status_code == 401 and r.get_json()['error'] == 'invalid_client'


def test_my_tokens_shows_the_connector_address(team):
    page = team['clients']['owner'].get('/account/tokens').get_data(as_text=True)
    assert 'Connector address' in page and '//localhost/mcp' in page
