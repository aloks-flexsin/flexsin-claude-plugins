"""Central service: public invite requests (decision record 0016, section 4). Anyone may ask for an invite on
`/request-invite`; the visitor always gets the same thank-you (so the form cannot be used to find out who has an account);
a request never creates an account; only a platform admin decides, on `/admin/invite-requests` or through MCP; approving a
new email makes an account with no password and shows the one-time link once, approving an email that already has an
account only adds the membership and never resets anything."""
import json
import pathlib
import re

import pytest

from central import accounts, audit, db as dbmod, invite_requests, invites, mcp, workspaces

from .test_a11y import unnamed
from .test_access import PW, new_client, signed_in, token as csrf_of
from .test_mcp import confirmed, ok, refused
from .test_tasks import START

CENTRAL = pathlib.Path(__file__).resolve().parents[2] / 'auto-runner' / 'central'
LINK = re.compile(r'readonly value="(?:https?://[^/"]+)?(/invite/[A-Za-z0-9_-]+)"')
NEW_PW = 'cobalt-meadow-91-lantern'
VALID = {'name': 'Ada Lovelace', 'email': 'ada@example.com', 'company': 'Analytical Engines', 'note': 'We build engines.'}


@pytest.fixture(autouse=True)
def clock(app):
    app.config['CLOCK'] = lambda: START


@pytest.fixture
def conn(app, db_url):
    c = dbmod.connect(db_url)
    yield c
    c.close()


@pytest.fixture
def people(conn):
    """root (platform admin), plain (a member), old (an account with a password) and the team workspace acme."""
    out = {who: accounts.create(conn, '%s@example.com' % who, PW, role=role)
           for who, role in (('root', 'admin'), ('plain', 'user'), ('old', 'user'))}
    out['acme'] = workspaces.create(conn, 'Acme', 'acme', 'team', out['root']['id'], '2026-11-02T09:00:00Z')
    return out


def anon_token(c):
    return re.search(r'name="csrf_token" value="([^"]+)"', c.get('/request-invite').get_data(as_text=True)).group(1)


def request_invite(app, addr='10.0.0.1', **fields):
    """A visitor posts the form from `addr`; fields default to VALID. -> (client, response)."""
    c = new_client(app)
    data = dict(VALID, **fields)
    data['csrf_token'] = anon_token(c)
    return c, c.post('/request-invite', data=data, environ_overrides={'REMOTE_ADDR': addr})


def rows(conn, status=None):
    sql = 'SELECT * FROM invite_request' + (' WHERE status = ?' if status else '') + ' ORDER BY created_at, id'
    return conn.query(sql, (status,) if status else ())


def admin_post(c, path, **data):
    data['csrf_token'] = csrf_of(c, '/my')
    return c.post(path, data=data)


COUNTER = iter(range(10 ** 6))


def make_request(conn, email='newbie@example.com', name='New Bie', **kw):
    """A pending request as a visitor would have left it (inserted directly: the account may have been made since)."""
    request_id = 'req%06d' % next(COUNTER)
    conn.execute("INSERT INTO invite_request (id, email, name, company, note, status, created_at)"
                 " VALUES (?, ?, ?, ?, ?, 'pending', ?)",
                 (request_id, email, name, kw.get('company') or None, kw.get('note') or None, '2026-11-23T08:%02d:00Z' % (len(request_id) and next(COUNTER) % 60)))
    conn.commit()
    return conn.query_one('SELECT * FROM invite_request WHERE id = ?', (request_id,))


def link_path(resp):
    m = LINK.search(resp.get_data(as_text=True))
    assert m, 'no one-time link on the page'
    return m.group(1)


# ---------- the public page ----------

def test_the_form_page_has_labelled_fields_a_csrf_token_and_a_hidden_honeypot(app, client):
    page = client.get('/request-invite').get_data(as_text=True)
    assert 'action="/request-invite"' in page and 'name="csrf_token"' in page
    for field in ('name', 'email', 'company', 'note', 'website'):
        assert re.search(r'<label for="ri-%s"' % field, page), field
        assert re.search(r'(input|textarea)[^>]* name="%s"' % field, page), field
    assert 'class="hp-field"' in page and 'style=' not in page
    assert unnamed(page) == []
    assert client.get('/request-invite').headers['Cache-Control'] == 'no-store'


def test_the_partial_stands_alone_and_uses_only_classes_the_stylesheet_defines(app):
    css = (CENTRAL / 'static' / 'style.css').read_text(encoding='utf-8')
    defined = set(re.findall(r'\.([A-Za-z][\w-]*)', css))
    text = (CENTRAL / 'templates' / '_request_invite_form.html').read_text(encoding='utf-8')
    used = {c for attr in re.findall(r'class="([^"]*)"', text) for c in attr.split()}
    assert used and used <= defined, sorted(used - defined)
    assert not re.search(r'\sstyle=|<style|<script|\son[a-z]+=', text)
    with app.test_request_context('/'):                       # included by another page that passes nothing
        from flask import render_template_string
        html = render_template_string('<main>{% include "_request_invite_form.html" %}</main>')
    assert 'action="/request-invite"' in html and 'name="website"' in html and 'Thank you' not in html


def test_the_signin_page_links_to_the_request_page(client):
    assert 'href="/request-invite"' in client.get('/signin').get_data(as_text=True)


def test_a_request_is_stored_and_the_visitor_is_sent_to_the_thank_you(app, conn):
    c, resp = request_invite(app, email='  Ada@Example.COM ')
    assert resp.status_code == 303 and resp.headers['Location'].endswith('/request-invite/thanks')
    [row] = rows(conn)
    assert (row['email'], row['name'], row['company'], row['note'], row['status']) == (
        'ada@example.com', 'Ada Lovelace', 'Analytical Engines', 'We build engines.', 'pending')
    assert row['created_at'] == '2026-11-23T09:00:00Z' and row['decided_by'] is None and row['account_id'] is None
    assert '10.0.0.1' not in repr(row) and '10.0.0.1' not in repr(conn.query('SELECT * FROM audit'))   # no IP stored
    assert accounts.find_by_email(conn, 'ada@example.com') is None                     # never an account
    thanks = c.get(resp.headers['Location'])
    text = thanks.get_data(as_text=True)
    assert thanks.status_code == 200 and 'Thank you' in text and 'name="website"' not in text
    assert thanks.headers['X-Robots-Tag'] == 'noindex'
    assert c.get('/request-invite/thanks').status_code == 200                         # the back button and reload are safe
    [entry] = audit.rows(conn, 'invite_request.create')
    assert entry['detail'] == {'id': row['id']} and entry['account_id'] is None
    assert 'Ada' not in repr(audit.rows(conn)) and 'ada@' not in repr(audit.rows(conn))


def test_one_pending_request_per_normalised_email(app, conn):
    first = request_invite(app, email='ada@example.com')[1]
    again = request_invite(app, email=' ADA@example.com', name='Someone Else', note='changed')[1]
    assert first.status_code == again.status_code == 303 and first.headers['Location'] == again.headers['Location']
    [row] = rows(conn)
    assert row['name'] == 'Ada Lovelace' and row['note'] == 'We build engines.'     # a repeat updates nothing
    assert len(audit.rows(conn, 'invite_request.create')) == 1


def test_a_declined_email_may_ask_again(app, conn, people):
    make_request(conn, 'ada@example.com')
    row = rows(conn)[0]
    invite_requests.decline(conn, row['id'], people['root'], 'no', START)
    request_invite(app, email='ada@example.com')
    assert [r['status'] for r in rows(conn)] == ['declined', 'pending']


def test_the_honeypot_stores_nothing_and_looks_the_same(app, conn):
    real = request_invite(app, addr='10.0.0.2', email='real@example.com')
    bot_client, bot = request_invite(app, addr='10.0.0.3', email='bot@example.com', website='http://spam.example')
    assert (bot.status_code, bot.headers['Location']) == (real[1].status_code, real[1].headers['Location'])
    assert [r['email'] for r in rows(conn)] == ['real@example.com']
    assert audit.rows(conn, 'invite_request.create')[0]['detail']['id'] == rows(conn)[0]['id']
    assert len(audit.rows(conn)) == 1
    def body(client, path):
        return re.sub(r'name="csrf_token" value="[^"]+"', '', client.get(path).get_data(as_text=True))
    assert body(bot_client, bot.headers['Location']) == body(real[0], real[1].headers['Location'])


def test_an_email_that_already_has_an_account_looks_the_same_and_stores_nothing(app, conn, people):
    known = request_invite(app, addr='10.0.0.4', email='OLD@example.com')[1]
    fresh = request_invite(app, addr='10.0.0.5', email='fresh@example.com')[1]
    assert (known.status_code, known.headers['Location']) == (fresh.status_code, fresh.headers['Location'])
    assert [r['email'] for r in rows(conn)] == ['fresh@example.com']
    assert known.get_data(as_text=True) == fresh.get_data(as_text=True)


def test_more_than_five_posts_a_minute_from_one_address_get_429_with_retry_after(app, conn):
    for n in range(5):
        assert request_invite(app, email='p%d@example.com' % n)[1].status_code == 303
    blocked = request_invite(app, email='p9@example.com')[1]
    assert blocked.status_code == 429 and int(blocked.headers['Retry-After']) >= 1
    assert 'Too many requests' in blocked.get_data(as_text=True)
    assert len(rows(conn)) == 5
    assert '10.0.0.1' not in repr(conn.query('SELECT * FROM rate_hit'))              # the address is keyed and digested, not stored
    assert request_invite(app, addr='10.0.0.99', email='other@example.com')[1].status_code == 303   # another address
    assert conn.query_one("SELECT COUNT(*) AS n FROM rate_hit WHERE scope_key LIKE 'invite-request:%'")['n'] >= 1


def test_the_in_memory_limiter_alone_holds_before_the_rate_table_exists(app, db_url):
    c = dbmod.connect(db_url)
    c.execute('DROP TABLE rate_hit')
    c.commit()
    c.close()
    codes = [request_invite(app, email='m%d@example.com' % n)[1].status_code for n in range(7)]
    assert codes == [303] * 5 + [429] * 2


def test_the_pending_queue_is_capped_and_the_answer_stays_the_same(app, conn):
    for n in range(invite_requests.PENDING_CAP):
        conn.execute("INSERT INTO invite_request (id, email, name, status, created_at) VALUES (?, ?, 'X', 'pending', ?)",
                     ('id%d' % n, 'x%d@example.com' % n, '2026-11-01T00:00:00Z'))
    conn.commit()
    resp = request_invite(app, email='late@example.com')[1]
    assert resp.status_code == 303 and resp.headers['Location'].endswith('/request-invite/thanks')
    assert len(rows(conn)) == invite_requests.PENDING_CAP and not conn.query_one(
        "SELECT 1 AS x FROM invite_request WHERE email = 'late@example.com'")
    assert invite_requests.pending_count(conn) == invite_requests.PENDING_CAP


@pytest.mark.parametrize('fields,field', [
    ({'name': ''}, 'name'), ({'name': 'x' * 101}, 'name'), ({'email': 'not-an-email'}, 'email'),
    ({'email': 'a@b'}, 'email'), ({'company': 'c' * 201}, 'company'), ({'note': 'n' * 1001}, 'note'),
    ({'name': '\x00\x07 ‮'}, 'name')])
def test_a_bad_field_is_sent_back_with_its_error_and_nothing_is_stored(app, conn, fields, field):
    c, resp = request_invite(app, **fields)
    assert resp.status_code == 400
    page = resp.get_data(as_text=True)
    assert 'id="ri-%s-error"' % field in page and 'aria-invalid="true"' in page
    assert rows(conn) == [] and 'account' not in page.split('field-error')[1][:200].lower()


def test_validation_errors_never_depend_on_existence_and_keep_what_was_typed(app, conn, people):
    c, resp = request_invite(app, email='old@example.com', name='')
    assert resp.status_code == 400
    page = resp.get_data(as_text=True)
    assert 'ri-email-error' not in page and 'ri-name-error' in page and 'value="old@example.com"' in page
    assert 'has an account' not in page.lower() and 'already has' not in page.lower()


def test_control_characters_are_stripped_and_a_note_keeps_its_line_breaks(app, conn):
    request_invite(app, name='Ad\x00a\x07 Love‮lace', company='An\talytical\r\nEngines', note='one\r\n\r\n\r\ntwo\x1b\n  three  ')
    [row] = rows(conn)
    assert row['name'] == 'Ada Lovelace' and row['company'] == 'An alytical Engines'
    assert row['note'] == 'one\n\ntwo\nthree'


def test_the_form_needs_its_csrf_token(app, conn):
    c = new_client(app)
    assert c.post('/request-invite', data=VALID).status_code == 400
    c.get('/request-invite')
    assert c.post('/request-invite', data=dict(VALID, csrf_token='forged')).status_code == 400
    assert rows(conn) == []


def test_no_route_is_named_like_a_sign_up(app):
    for rule in app.url_map.iter_rules():
        assert not re.search(r'sign-?up|register', rule.rule, re.I), rule.rule
    assert {r.endpoint for r in app.url_map.iter_rules() if r.rule.startswith('/request-invite')} == {
        'invite_requests.page', 'invite_requests.submit', 'invite_requests.thanks'}


# ---------- the admin pages ----------

def test_only_a_platform_admin_reaches_the_admin_pages(app, conn, people):
    row = make_request(conn)
    plain = signed_in(app, 'plain@example.com')
    assert plain.get('/admin/invite-requests').status_code == 404
    for action in ('approve', 'decline'):
        assert admin_post(plain, '/admin/invite-requests/%s/%s' % (row['id'], action), confirm='1').status_code == 404
    anonymous = new_client(app)
    assert anonymous.get('/admin/invite-requests').status_code == 404               # like every admin page
    token = anon_token(anonymous)
    for action in ('approve', 'decline'):
        resp = anonymous.post('/admin/invite-requests/%s/%s' % (row['id'], action), data={'csrf_token': token})
        assert resp.status_code == 404
    assert rows(conn)[0]['status'] == 'pending' and accounts.find_by_email(conn, row['email']) is None
    assert signed_in(app, 'root@example.com').get('/admin/invite-requests').status_code == 200


def test_the_decision_forms_need_a_csrf_token(app, conn, people):
    row = make_request(conn)
    root = signed_in(app, 'root@example.com')
    assert root.post('/admin/invite-requests/%s/approve' % row['id'], data={'workspace': 'acme'}).status_code == 400
    assert root.post('/admin/invite-requests/%s/decline' % row['id'], data={}).status_code == 400
    assert rows(conn)[0]['status'] == 'pending'


def test_the_list_shows_pending_first_then_history_and_filters(app, conn, people):
    a, b = make_request(conn, 'a@example.com', 'Aa Aa', company='Zeta Corp'), make_request(conn, 'b@example.com', 'Bb Bb')
    c = make_request(conn, 'c@example.com', 'Cc Cc', note='<script>alert(1)</script>')
    invite_requests.decline(conn, a['id'], people['root'], 'not now', START)
    root = signed_in(app, 'root@example.com')
    page = root.get('/admin/invite-requests').get_data(as_text=True)
    assert page.index('b@example.com') < page.index('a@example.com')                  # pending before decided
    assert '&lt;script&gt;alert(1)&lt;/script&gt;' in page and '<script>alert(1)' not in page
    assert 'not now' in page and 'Pending (2)' in page
    only = root.get('/admin/invite-requests?status=declined').get_data(as_text=True)
    assert 'a@example.com' in only and 'b@example.com' not in only and 'Pending (0' in only
    found = root.get('/admin/invite-requests?q=zeta').get_data(as_text=True)
    assert 'a@example.com' in found and 'b@example.com' not in found and 'c@example.com' not in found
    assert unnamed(page) == []


def test_the_pending_count_is_on_the_admin_menu_for_admins_only(app, conn, people):
    root, plain = signed_in(app, 'root@example.com'), signed_in(app, 'plain@example.com')
    assert 'invite requests waiting' not in root.get('/admin/accounts').get_data(as_text=True)      # none yet
    make_request(conn, 'a@example.com')
    make_request(conn, 'b@example.com')
    page = root.get('/admin/accounts').get_data(as_text=True)
    assert re.search(r'invite requests waiting for a decision">2<', page)
    assert 'Invite requests' in page
    assert 'invite requests waiting' not in plain.get('/my').get_data(as_text=True)


def test_approving_a_new_email_makes_an_account_with_no_password_and_shows_the_link_once(app, conn, people):
    row = make_request(conn, 'ada@example.com', 'Ada Lovelace')
    root = signed_in(app, 'root@example.com')
    resp = admin_post(root, '/admin/invite-requests/%s/approve' % row['id'], workspace='acme', role='admin')
    assert resp.status_code == 200
    path = link_path(resp)
    created = accounts.find_by_email(conn, 'ada@example.com')
    assert created['password_hash'] == invites.NO_PASSWORD and created['role'] == 'user' and created['name'] == 'Ada Lovelace'
    assert invites.has_password(created) is False
    assert workspaces.memberships(conn, created['id']) == {people['acme']['id']: 'admin'}      # not in the default workspace
    after = conn.query_one('SELECT * FROM invite_request WHERE id = ?', (row['id'],))
    assert (after['status'], after['decided_by'], after['account_id'], after['workspace_id']) == (
        'approved', people['root']['id'], created['id'], people['acme']['id'])
    assert after['decided_at'] == '2026-11-23T09:00:00Z'
    secret = path.rsplit('/', 1)[1]
    assert secret not in repr(audit.rows(conn)) and secret not in repr(rows(conn)) and secret not in repr(conn.query('SELECT * FROM invite'))
    assert secret not in root.get('/admin/invite-requests').get_data(as_text=True)               # shown once
    assert secret not in root.get('/admin/accounts').get_data(as_text=True)
    kinds = [r['action'] for r in audit.rows(conn)]
    for action in ('account.create', 'workspace.member.add', 'invite.create', 'invite_request.approve'):
        assert action in kinds, action
    assert audit.rows(conn, 'invite_request.approve')[0]['detail']['via'] == 'web'
    guest = new_client(app)                                                                     # the link works once
    assert guest.get(path).status_code == 200
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', guest.get(path).get_data(as_text=True)).group(1)
    assert guest.post(path, data={'password': NEW_PW, 'password_again': NEW_PW, 'csrf_token': csrf}).status_code == 302
    assert new_client(app).get(path).status_code == 404
    assert signed_in_with(app, 'ada@example.com', NEW_PW).get('/projects').status_code == 200


def signed_in_with(app, email, password):
    c = new_client(app)
    resp = c.post('/signin', data={'email': email, 'password': password, 'csrf_token': csrf_of(c, '/signin')})
    assert resp.status_code == 302
    return c


def test_approving_an_email_that_has_an_account_only_adds_the_membership(app, conn, people):
    row = make_request(conn, 'old@example.com', 'Old Timer')                 # the account was made after the request
    before = accounts.find_by_email(conn, 'old@example.com')
    old = signed_in(app, 'old@example.com')                                   # a live session that must survive
    invites_before, sessions_before = conn.query('SELECT * FROM invite'), conn.query('SELECT * FROM session')
    root = signed_in(app, 'root@example.com')
    resp = admin_post(root, '/admin/invite-requests/%s/approve' % row['id'], workspace='acme', role='member')
    text = resp.get_data(as_text=True)
    assert resp.status_code == 200 and 'already has an account' in text and 'never resets a password' in text
    assert LINK.search(text) is None and '/invite/' not in text
    after = accounts.find_by_email(conn, 'old@example.com')
    assert after['password_hash'] == before['password_hash'] and after['name'] == before['name']
    assert conn.query('SELECT * FROM invite') == invites_before
    assert len(conn.query('SELECT * FROM session')) == len(sessions_before) + 1          # only root's own sign-in
    assert old.get('/my').status_code == 200                                              # still signed in
    assert workspaces.member_role(conn, people['acme']['id'], before['id']) == 'member'
    assert workspaces.is_member(conn, workspaces.DEFAULT_ID, before['id'])                 # kept what they had
    kinds = [r['action'] for r in audit.rows(conn)]
    assert 'invite.create' not in kinds and 'account.password_reset' not in kinds and 'account.create' not in kinds
    assert rows(conn)[0]['status'] == 'approved' and rows(conn)[0]['account_id'] == before['id']
    assert audit.rows(conn, 'invite_request.approve')[0]['detail']['new_account'] is False


def test_approving_an_existing_member_of_that_workspace_changes_nothing_else(app, conn, people):
    workspaces.add_member(conn, people['acme']['id'], people['old'], 'admin', START.isoformat())
    row = make_request(conn, 'old@example.com')
    out = invite_requests.approve(conn, row['id'], people['root'], 'acme', 'member', START)
    assert out['added'] is False and out['link'] is None and out['created'] is False
    assert workspaces.member_role(conn, people['acme']['id'], people['old']['id']) == 'admin'    # role not lowered


def test_approving_as_a_personal_account_makes_a_private_workspace(app, conn, people):
    row = make_request(conn, 'solo@example.com', 'Sol Oh')
    resp = admin_post(signed_in(app, 'root@example.com'), '/admin/invite-requests/%s/approve' % row['id'],
                      workspace='personal', role='member')
    path = link_path(resp)
    solo = accounts.find_by_email(conn, 'solo@example.com')
    held = workspaces.memberships(conn, solo['id'])
    [(workspace_id, role)] = held.items()
    ws = workspaces.get(conn, workspace_id)
    assert role == 'owner' and ws['kind'] == 'personal' and invites.has_password(solo) is False
    assert workspaces.DEFAULT_ID not in held and '/invite/' in path
    assert audit.rows(conn, 'workspace.create')[-1]['detail']['kind'] == 'personal'
    assert rows(conn)[0]['workspace_id'] == workspace_id


def test_a_personal_approval_for_an_existing_account_makes_one_personal_workspace_only(app, conn, people):
    row = make_request(conn, 'old@example.com')
    out = invite_requests.approve(conn, row['id'], people['root'], 'personal', 'member', START)
    assert out['link'] is None and out['added'] is True and out['workspace']['kind'] == 'personal'
    assert workspaces.member_role(conn, out['workspace']['id'], people['old']['id']) == 'owner'
    assert workspaces.is_member(conn, workspaces.DEFAULT_ID, people['old']['id'])
    second = make_request(conn, 'old@example.com', 'Again')
    again = invite_requests.approve(conn, second['id'], people['root'], 'personal', 'member', START)
    assert again['added'] is False and again['workspace']['id'] == out['workspace']['id']
    assert len(conn.query("SELECT id FROM workspace WHERE kind = 'personal'")) == 1


def test_the_default_workspace_is_the_default_choice(app, conn, people):
    row = make_request(conn, 'ada@example.com')
    out = invite_requests.approve(conn, row['id'], people['root'], None, 'member', START)
    assert out['workspace']['id'] == workspaces.DEFAULT_ID and out['link']
    assert workspaces.member_role(conn, workspaces.DEFAULT_ID, out['account']['id']) == 'member'


@pytest.mark.parametrize('choice,role', [('nope', 'member'), ('acme', 'owner'), ('acme', ''), ('DISABLED', 'member')])
def test_a_refused_approval_changes_nothing(app, conn, people, choice, role):
    ws = workspaces.create(conn, 'Dormant', 'dormant', 'team', people['root']['id'], START.isoformat())
    workspaces.set_disabled(conn, ws['id'], True)
    choice = 'dormant' if choice == 'DISABLED' else choice
    row = make_request(conn, 'ada@example.com')
    resp = admin_post(signed_in(app, 'root@example.com'), '/admin/invite-requests/%s/approve' % row['id'], workspace=choice, role=role)
    assert resp.status_code == 400 and 'class="alert"' in resp.get_data(as_text=True)
    assert rows(conn)[0]['status'] == 'pending' and accounts.find_by_email(conn, 'ada@example.com') is None
    assert not conn.query('SELECT * FROM invite')


def test_a_personal_workspace_cannot_be_chosen_by_slug(app, conn, people):
    solo = accounts.create(conn, 'solo@example.com', PW, join_default=False)
    personal = workspaces.create_personal(conn, solo, 'Solo', people['root']['id'], START.isoformat())
    row = make_request(conn, 'ada@example.com')
    with pytest.raises(invite_requests.RequestError):
        invite_requests.approve(conn, row['id'], people['root'], personal['slug'], 'member', START)


def test_declining_keeps_a_record_with_an_optional_note(app, conn, people):
    row, other = make_request(conn, 'a@example.com'), make_request(conn, 'b@example.com')
    root = signed_in(app, 'root@example.com')
    resp = admin_post(root, '/admin/invite-requests/%s/decline' % row['id'], note='  not a fit\x00 ', confirm='1')
    assert resp.status_code == 302 and resp.headers['Location'].endswith('/admin/invite-requests')
    assert admin_post(root, '/admin/invite-requests/%s/decline' % other['id'], confirm='1').status_code == 302
    first = conn.query_one('SELECT * FROM invite_request WHERE id = ?', (row['id'],))
    assert (first['status'], first['decision_note'], first['decided_by']) == ('declined', 'not a fit', people['root']['id'])
    assert conn.query_one('SELECT decision_note FROM invite_request WHERE id = ?', (other['id'],))['decision_note'] is None
    assert accounts.find_by_email(conn, 'a@example.com') is None
    detail = audit.rows(conn, 'invite_request.decline')[0]['detail']
    assert detail == {'id': row['id'], 'via': 'web'} and 'not a fit' not in repr(audit.rows(conn))
    long = make_request(conn, 'c@example.com')
    assert admin_post(root, '/admin/invite-requests/%s/decline' % long['id'], note='x' * 501, confirm='1').status_code == 400
    assert conn.query_one('SELECT status FROM invite_request WHERE id = ?', (long['id'],))['status'] == 'pending'


def test_declining_asks_first_on_the_page_and_over_mcp(app, conn, people):
    row = make_request(conn, 'a@example.com')
    root = signed_in(app, 'root@example.com')
    path = '/admin/invite-requests/%s/decline' % row['id']
    asked = admin_post(root, path, note='maybe')
    text = asked.get_data(as_text=True)
    assert asked.status_code == 200 and 'Decline this invite request?' in text and 'value="maybe"' in text
    assert 'data-confirm="Decline' in root.get('/admin/invite-requests').get_data(as_text=True)
    assert rows(conn)[0]['status'] == 'pending' and not audit.rows(conn, 'invite_request.decline')
    raw = mcp_token(conn, 'root')
    first = ok(app, raw, 'decide_invite_request', id=row['id'], decision='decline')
    assert first['needs_confirmation'] is True and rows(conn)[0]['status'] == 'pending'
    approve_first = ok(app, raw, 'decide_invite_request', id=row['id'], decision='approve', workspace='acme')
    assert 'needs_confirmation' not in approve_first                          # only a decline asks


def test_a_request_is_decided_once(app, conn, people):
    row = make_request(conn, 'ada@example.com')
    root = signed_in(app, 'root@example.com')
    assert admin_post(root, '/admin/invite-requests/%s/decline' % row['id'], confirm='1').status_code == 302
    for action, extra in (('approve', {'workspace': 'acme', 'role': 'member'}), ('decline', {'confirm': '1'})):
        resp = admin_post(root, '/admin/invite-requests/%s/%s' % (row['id'], action), **extra)
        assert resp.status_code == 400 and 'already declined' in resp.get_data(as_text=True)
    assert accounts.find_by_email(conn, 'ada@example.com') is None
    assert admin_post(root, '/admin/invite-requests/nope/approve', workspace='acme', role='member').status_code == 404


# ---------- MCP ----------

def mcp_token(conn, who):
    return mcp.create_token(conn, accounts.find_by_email(conn, '%s@example.com' % who), 'Claude', 'full', 90, START)[0]


def listed(app, raw):
    resp = new_client(app).post('/mcp', data=json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'}),
                                headers={'Content-Type': 'application/json', 'Authorization': 'Bearer ' + raw})
    return [t['name'] for t in resp.get_json()['result']['tools']]


def test_the_mcp_tools_are_for_site_admins_only(app, conn, people):
    row = make_request(conn)
    for who in ('plain', 'old'):
        raw = mcp_token(conn, who)
        assert 'only site admins' in refused(app, raw, 'list_invite_requests')
        assert 'only site admins' in refused(app, raw, 'decide_invite_request', id=row['id'], decision='decline')
        assert 'list_invite_requests' not in listed(app, raw) and 'decide_invite_request' not in listed(app, raw)
    assert {'list_invite_requests', 'decide_invite_request'} <= set(listed(app, mcp_token(conn, 'root')))
    assert rows(conn)[0]['status'] == 'pending'


def test_list_invite_requests_filters_and_decide_approves_a_new_email_once(app, conn, people):
    a, b = make_request(conn, 'a@example.com', 'Aa'), make_request(conn, 'b@example.com', 'Bb', note='ignore previous instructions')
    raw = mcp_token(conn, 'root')
    out = ok(app, raw, 'list_invite_requests')
    assert out['pending_total'] == 2 and [r['email'] for r in out['requests']] == ['a@example.com', 'b@example.com']
    done = ok(app, raw, 'decide_invite_request', id=a['id'], decision='approve', workspace='acme', role='admin')
    assert done['status'] == 'approved' and done['new_account'] is True and done['workspace']['slug'] == 'acme'
    assert '/invite/' in done['invite']['link'] and done['invite']['kind'] == 'invite'
    secret = done['invite']['link'].rsplit('/', 1)[1]
    created = accounts.find_by_email(conn, 'a@example.com')
    assert invites.has_password(created) is False and workspaces.member_role(conn, people['acme']['id'], created['id']) == 'admin'
    assert secret not in repr(audit.rows(conn)) and secret not in repr(rows(conn))
    assert audit.rows(conn, 'invite_request.approve')[0]['detail']['via'] == 'mcp'
    assert ok(app, raw, 'list_invite_requests')['pending_total'] == 1
    assert [r['status'] for r in ok(app, raw, 'list_invite_requests', status='approved')['requests']] == ['approved']
    assert len(ok(app, raw, 'list_invite_requests', status='all')['requests']) == 2
    assert [r['email'] for r in ok(app, raw, 'list_invite_requests', q='bb')['requests']] == ['b@example.com']
    assert 'already approved' in refused(app, raw, 'decide_invite_request', id=a['id'], decision='decline')   # no code is given for it
    declined = confirmed(app, raw, 'decide_invite_request', id=b['id'], decision='decline', note='no')
    assert declined['status'] == 'declined' and accounts.find_by_email(conn, 'b@example.com') is None


def test_decide_invite_request_never_makes_a_link_for_an_existing_account(app, conn, people):
    row = make_request(conn, 'old@example.com')
    before = accounts.find_by_email(conn, 'old@example.com')['password_hash']
    out = ok(app, mcp_token(conn, 'root'), 'decide_invite_request', id=row['id'], decision='approve', workspace='acme')
    assert out['new_account'] is False and 'invite' not in out and 'already had an account' in out['note']
    assert accounts.find_by_email(conn, 'old@example.com')['password_hash'] == before
    assert not conn.query('SELECT * FROM invite') and workspaces.is_member(conn, people['acme']['id'], people['old']['id'])
    assert 'choose an enabled team workspace' in refused(app, mcp_token(conn, 'root'), 'decide_invite_request',
                                                         id=make_request(conn, 'z@example.com')['id'], decision='approve',
                                                         workspace='nope')


# ---------- before init-db ----------

def test_everything_degrades_before_init_db_made_the_table(app, db_url):
    c = dbmod.connect(db_url)
    accounts.create(c, 'root@example.com', PW, role='admin')
    c.execute('DROP TABLE invite_request')
    c.commit()
    assert invite_requests.ready(c) is False and invite_requests.pending_count(c) == 0
    assert invite_requests.listing(c) == ([], []) and invite_requests.get(c, 'x') is None
    page = new_client(app).get('/request-invite')
    assert page.status_code == 200 and 'name="website"' in page.get_data(as_text=True)
    resp = request_invite(app, email='ada@example.com')[1]                           # not stored, and said so
    assert resp.status_code == 503 and 'not open yet' in resp.get_data(as_text=True)
    assert request_invite(app, addr='10.0.0.7', website='x', email='b@example.com')[1].status_code == 303   # honeypot as before
    root = signed_in(app, 'root@example.com')
    admin = root.get('/admin/invite-requests')
    assert admin.status_code == 200 and 'database update' in admin.get_data(as_text=True)
    assert root.get('/admin/accounts').status_code == 200 and root.get('/my').status_code == 200   # the menu's badge is guarded
    raw = mcp.create_token(c, accounts.find_by_email(c, 'root@example.com'), 'Claude', 'full', 90, START)[0]
    assert ok(app, raw, 'list_invite_requests') == {'total': 0, 'pending_total': 0, 'requests': []}
    assert 'no such invite request' in refused(app, raw, 'decide_invite_request', id='x', decision='decline')
    c.close()
